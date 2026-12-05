"""CD 擷取與本機標籤編輯：先驗證副本，再提交；僅保留 JSON 檔名紀錄。"""
import copy
from contextlib import ExitStack
import ctypes
import json
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time

from mutagen import File as MutagenFile
from mutagen.flac import FLAC, Picture
from mutagen.id3 import APIC, TIT2, TPE1, TPE2, TALB, TCON, TRCK, TPOS, TDRC
from mutagen.mp4 import MP4, MP4Cover
from mutagen.wave import WAVE
from PIL import Image

from config import FORMAT_SETTINGS, FREAC_EXE, FFMPEG_EXE, DEFAULT_FILENAME_TEMPLATE
from fileops import FileTransaction, check_space, publish, digest
from encoding import PROFILES, validate_encoding, encoder_arguments
from artwork import copy_tags_and_pictures
from utils import (contained_path, resource_path, sanitize_filename, format_track_filename,
                   validate_filename_template, get_cd_drives, user_data_dir)
from verification import (verification_options, validate_toc, track_frames, wave_fingerprint, first_pcm_difference,
                          new_report, save_report)
from health import health_options, reference_bytes, parse_dbar, parse_ctdb, offline_checks
from cd_offset import cd_read_configuration, apply_last_track_offset, read_speed_label

FORMATS = ('mp3', 'flac', 'm4a', 'wav')
ALBUM_FIELDS = ('artist', 'album', 'year', 'genre', 'disc', 'total_discs', 'total_tracks')


def number_pair(value):
    parts = str(value or '').split('/', 1)
    return parts[0].strip(), parts[1].strip() if len(parts) > 1 else ''


def positive(value, label, allow_empty=False):
    if allow_empty and str(value or '').strip() == '':
        return 0
    if not re.fullmatch(r'[0-9]+', str(value)) or int(value) < 1:
        raise ValueError(f'{label}必須是正整數')
    return int(value)


def effective_metadata(meta, track):
    result = dict(meta)
    original = track.get('_original', {})
    loaded = meta.get('_loaded_values', {})
    for field in ALBUM_FIELDS:
        if loaded and not meta.get('_apply_album_fields') and meta.get(field, '') != loaded.get(field, ''):
            result[field] = meta.get(field, '')
        elif field in ('disc', 'total_discs', 'total_tracks') and field in track:
            result[field] = track[field]
        elif (original and not meta.get('_apply_album_fields')
              and meta.get(field, '') == loaded.get(field, '')):
            result[field] = original.get(field, '')
    return result


def validate_metadata(meta):
    if not meta or not meta.get('tracks'):
        raise ValueError('沒有可處理的曲目')
    for track in meta['tracks']:
        if track.get('_skip'):
            continue
        current = effective_metadata(meta, track)
        num = positive(track.get('num'), '曲號')
        disc = positive(current.get('disc', '1') or '1', '碟號')
        discs = positive(current.get('total_discs', '') or '', '總碟數', allow_empty=True)
        total = positive(current.get('total_tracks', ''), '總曲數', allow_empty=True)
        if discs and disc > discs:
            raise ValueError('碟號不可大於總碟數')
        if total and num > total:
            raise ValueError('曲號不可大於總曲數')
        year = str(current.get('year', ''))
        if year and year != track.get('_original', {}).get('year') and not re.fullmatch(r'\d{4}(?:-\d{2}(?:-\d{2})?)?', year):
            raise ValueError('年份請輸入四位數或 YYYY-MM-DD；不明年份可留空')


def tag_title(meta, track):
    if (track.get('_original') and not meta.get('_apply_album_fields')
            and track['title'] == track.get('_initial_title')):
        return track['_original'].get('title', '')
    return track['title']


def keep_missing_number(meta, track, field, total_field, value, total):
    original = track.get('_original', {})
    initial = track.get('_initial_num') if field == 'num' else (original.get('disc') or '1')
    return (bool(original) and not meta.get('_apply_album_fields') and not original.get(field)
            and str(value) == str(initial) and str(total) == str(original.get(total_field, '')))


def sorted_track_metadata(metadata):
    result = copy.deepcopy(metadata)
    def key(track):
        current = effective_metadata(metadata, track)
        def numeric(value):
            value = str(value or '').split('/')[0].strip()
            return int(value) if value.isdigit() and int(value) > 0 else float('inf')
        num = track.get('num', '')
        if track.get('_original') and not track['_original'].get('num') and num == track.get('_initial_num'):
            num = ''
        return numeric(current.get('disc') or '1'), numeric(num)
    result['tracks'] = sorted(result['tracks'], key=key)
    return result


def filename_values(meta, track):
    current = effective_metadata(meta, track)
    return dict(track=track['num'], title=track['title'], artist=track.get('artist', ''),
                albumartist=current.get('artist', ''), album=current.get('album', ''),
                disc=current.get('disc') or '1', year=str(current.get('year', ''))[:4],
                date=current.get('year', ''), genre=current.get('genre', ''),
                total_tracks=current.get('total_tracks', '') or (len(meta['tracks']) if not track.get('_original') else ''),
                total_discs=current.get('total_discs', ''))


def tag_update_plan(meta, track):
    current = effective_metadata(meta, track)
    num = str(track['num'])
    total = current.get('total_tracks', '')
    if not total and not track.get('_original'):
        total = str(max([int(t['num']) for t in meta['tracks'] if not t.get('_skip')] or [1]))
    disc, discs = str(current.get('disc') or '1'), str(current.get('total_discs') or '')
    keep_num = keep_missing_number(meta, track, 'num', 'total_tracks', num, total)
    keep_disc = keep_missing_number(meta, track, 'disc', 'total_discs', disc, discs)
    original = track.get('_original', {})
    if original and not meta.get('_apply_album_fields'):
        keep_num = keep_num or (num == original.get('num') and str(total) == str(original.get('total_tracks', '')))
        keep_disc = keep_disc or (disc == original.get('disc') and discs == str(original.get('total_discs', '')))
    fields = {'title': tag_title(meta, track), 'artist': track.get('artist', ''), 'albumartist': current.get('artist', ''),
              'album': current.get('album', ''), 'date': current.get('year', ''), 'genre': current.get('genre', '')}
    original_keys = {'artist': 'track_artist', 'albumartist': 'artist', 'date': 'year'}
    changed = {key for key in fields if not original or meta.get('_apply_album_fields')
               or str(fields[key]) != str(original.get(original_keys.get(key, key), ''))}
    action = meta.get('cover_action', 'replace_front' if meta.get('cover_path') and Path(meta['cover_path']).is_file() else 'keep')
    if action not in ('keep', 'replace_front', 'remove_front'):
        raise ValueError('不支援的封面操作')
    return dict(fields=fields, changed=changed, num=num, total=total, disc=disc, discs=discs,
                keep_num=keep_num, keep_disc=keep_disc, action=action)


class AudioRipperEngine:
    def __init__(self, logger_func):
        self.log = logger_func
        self.freac_path = resource_path(os.path.join('tools', FREAC_EXE))
        self.ffmpeg_path = resource_path(os.path.join('tools', FFMPEG_EXE))
        self.stop_flag = False
        self.running = False
        self._job_lock = threading.Lock()
        self.last_result = None
        self.last_backup = None
        self.progress = None

    def _report_progress(self, stage, index, total, detail='', fraction=0):
        if self.progress:
            self.progress(dict(stage=stage, index=index, total=total, detail=detail, fraction=fraction))

    def audio_specs(self, path):
        audio = MutagenFile(path)
        if audio is None or audio.info.length <= 0: raise ValueError('來源不是有效音訊')
        info = audio.info
        codec = str(getattr(info, 'codec', Path(path).suffix.lstrip('.')))
        floating = getattr(info, 'audio_format', 1) == 3
        if isinstance(audio, WAVE) and getattr(info, 'audio_format', 1) == 65534:
            with open(path, 'rb') as stream:
                stream.seek(12)
                while header := stream.read(8):
                    if len(header) != 8: break
                    chunk, size = struct.unpack('<4sI', header)
                    if chunk == b'fmt ':
                        fmt = stream.read(min(size, 40))
                        floating = len(fmt) >= 40 and fmt[24:40] == bytes.fromhex('0300000000001000800000aa00389b71')
                        break
                    stream.seek(size + size % 2, 1)
        return dict(codec=codec, sample_rate=getattr(info, 'sample_rate', 0), channels=getattr(info, 'channels', 0),
                    bits_per_sample=getattr(info, 'bits_per_sample', 0), bitrate=getattr(info, 'bitrate', 0),
                    duration=info.length, floating_point=floating,
                    lossy=Path(path).suffix.lower() == '.mp3' or codec.startswith('mp4a'))

    def check_tools(self):
        return [name for name, path in [(FREAC_EXE, self.freac_path), (FFMPEG_EXE, self.ffmpeg_path)]
                if not os.path.isfile(path)]

    def get_supported_freac_encoders(self):
        # 固定目前隨附的元件 ID；不在 UI 啟動時同步列舉硬體或啟動無限等候的工具。
        return ['sndfile', 'sndfile-wave']

    def request_stop(self):
        self.stop_flag = True

    @staticmethod
    def _get_drive_identity(drive):
        if os.name != 'nt':
            raise RuntimeError('目前 CD 擷取僅支援 Windows')
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32,
                                      ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
        kernel.CreateFileW.restype = ctypes.c_void_p
        kernel.DeviceIoControl.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32,
                                          ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]
        kernel.DeviceIoControl.restype = ctypes.c_int
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel.CreateFileW('\\\\.\\' + drive[:2].upper(), 0, 3, None, 3, 0, None)
        if handle == ctypes.c_void_p(-1).value:
            raise OSError('無法開啟所選光碟機以核對型號')
        try:
            query = ctypes.create_string_buffer(12)  # StorageDeviceProperty / PropertyStandardQuery
            def read_descriptor(size):
                output = ctypes.create_string_buffer(size)
                received = ctypes.c_uint32()
                if not kernel.DeviceIoControl(handle, 0x2D1400, query, 12, output, size,
                                              ctypes.byref(received), None):
                    raise OSError('無法讀取光碟機廠牌／型號')
                if received.value > size:
                    raise OSError('光碟機資訊長度不正確')
                return output.raw[:received.value]
            header = read_descriptor(8)
            if len(header) != 8:
                raise OSError('光碟機資訊標頭不完整')
            size = struct.unpack_from('<I', header, 4)[0]
            if not 36 <= size <= 65536:
                raise OSError('光碟機資訊大小不正確')
            data = read_descriptor(size)
            if len(data) < size or struct.unpack_from('<I', data, 4)[0] != size:
                raise OSError('光碟機資訊回應不完整')
            names = []
            for offset in struct.unpack_from('<II', data, 12):
                if offset == 0: continue
                if not 36 <= offset < size or b'\0' not in data[offset:]:
                    raise OSError('光碟機廠牌／型號欄位不正確')
                names.append(data[offset:].split(b'\0', 1)[0].decode('ascii').strip())
            name = ' '.join(' '.join(names).split())
            if not name: raise OSError('光碟機未回報廠牌／型號')
            return name
        finally:
            kernel.CloseHandle(handle)

    def _select_drive_id(self, drive):
        drive = drive.rstrip('\\').upper()
        drives = get_cd_drives()
        if drive not in drives:
            raise RuntimeError(f'所選 {drive} 不是目前可用的光碟機，請重整清單')
        name = self._get_drive_identity(drive)
        listing = self._run_tool([self.freac_path, '--list-drives'], timeout=20).decode('utf-8', errors='replace')
        entries = []
        for line in listing.splitlines():
            if not re.match(r'^\s*\d', line): continue
            entry = re.fullmatch(r'\s*(\d+)\s+(\d+:\d+:\d+)\s+(\S.*)', line)
            if not entry: raise RuntimeError('fre:ac 光碟機清單格式不完整，請保留記錄並重整光碟機')
            entries.append(entry.groups())
        if len({e[0] for e in entries}) != len(entries) or len({e[1] for e in entries}) != len(entries):
            raise RuntimeError('fre:ac 光碟機清單含重複識別碼，已停止')
        # CDRip 的 Adapter ID 不等於 Windows PortNumber，依唯一廠牌／型號核對。
        normalize = lambda value: ' '.join(value.split()).casefold()
        matches = [e for e in entries if normalize(e[2]) == normalize(name)]
        if len(matches) != 1 or any(normalize(self._get_drive_identity(d)) == normalize(name) for d in drives if d != drive):
            available = ', '.join(f'{e[1]} {e[2].strip()}' for e in entries) or '（未列出光碟機）'
            raise RuntimeError(f'所選 {drive}（{name}）無法唯一對應 fre:ac：{available}。若有同型號光碟機，請先只連接欲使用的一台再重整')
        if get_cd_drives() != drives:
            raise RuntimeError('光碟機清單在核對期間已變動，請重整後重試')
        self.log(f'已對應 {drive} → fre:ac {matches[0][1]}（{name}）')
        self._last_drive_identity = name
        self._last_freac_drive_name = matches[0][2].strip()
        return matches[0][1]

    def _run_tool(self, args, timeout=600, progress=None):
        if self.stop_flag:
            raise InterruptedError('已取消作業')
        started = time.monotonic()
        process = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        try:
            while True:
                if self.stop_flag or time.monotonic() - started > timeout:
                    process.terminate()
                    try:
                        process.communicate(timeout=3)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.communicate()
                    if self.stop_flag:
                        raise InterruptedError('已取消目前工具作業')
                    raise TimeoutError(f'{Path(args[0]).name} 超過 {timeout} 秒未完成')
                try:
                    stdout, stderr = process.communicate(timeout=0.1)
                    break
                except subprocess.TimeoutExpired as pending:
                    if progress and pending.output:
                        times = re.findall(rb'out_time_us=(\d+)', pending.output)
                        if times: progress(int(times[-1]) / 1000000)
                    continue
            if process.returncode:
                details = b'\n'.join(part for part in (stdout, stderr) if part).decode('utf-8', errors='replace').strip()
                raise RuntimeError(f'{Path(args[0]).name} 結束碼 {process.returncode}：{details[-1500:]}')
            if args[0] == self.freac_path and re.search(rb'Warning: Drive #.*does not exist\. Using first drive\.', stdout):
                raise RuntimeError('fre:ac 未找到指定光碟機並退回第一台，已停止發布音檔；請重整光碟機')
            return stdout
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()

    def read_local_metadata(self, filepaths):
        tracks = []
        for i, filename in enumerate(filepaths):
            path = Path(filename).resolve()
            values = dict.fromkeys(ALBUM_FIELDS, '')
            num, title, artist, duration = '', '', '', 0
            error = None
            try:
                fmt = path.suffix.lower()[1:]
                if fmt not in FORMATS:
                    raise ValueError('不支援的音檔格式')
                audio = MutagenFile(path)
                if audio is None or audio.info.length <= 0:
                    raise ValueError('無法讀取有效音訊')
                duration = audio.info.length
                if fmt in ('mp3', 'wav'):
                    tags = audio.tags or {}
                    def text(key):
                        value = tags.get(key)
                        return str(value.text[0]) if value is not None and value.text else ''
                    title, artist = text('TIT2'), text('TPE1')
                    values.update(artist=text('TPE2'), album=text('TALB'), year=text('TDRC'), genre=text('TCON'))
                    num, values['total_tracks'] = number_pair(text('TRCK'))
                    values['disc'], values['total_discs'] = number_pair(text('TPOS'))
                elif fmt == 'm4a':
                    def text(key):
                        return str(audio.get(key, [''])[0])
                    title, artist = text('\xa9nam'), text('\xa9ART')
                    values.update(artist=text('aART'), album=text('\xa9alb'), year=text('\xa9day'), genre=text('\xa9gen'))
                    number, total = audio.get('trkn', [(0, 0)])[0]
                    disc, discs = audio.get('disk', [(0, 0)])[0]
                    num = str(number) if number else ''
                    values.update(total_tracks=str(total) if total else '', disc=str(disc) if disc else '',
                                  total_discs=str(discs) if discs else '')
                else:
                    def text(key):
                        return str(audio.get(key, [''])[0])
                    title, artist = text('title'), text('artist')
                    values.update(artist=text('albumartist'), album=text('album'), year=text('date'), genre=text('genre'))
                    num, total = number_pair(text('tracknumber'))
                    disc, discs = number_pair(text('discnumber'))
                    values.update(total_tracks=text('tracktotal') or text('totaltracks') or total,
                                  disc=disc, total_discs=text('disctotal') or text('totaldiscs') or discs)
            except Exception as exc:
                error = str(exc)
                self.log(f'無法載入 {path.name}，將略過：{error}')
            original = dict(values, num=num, title=title, track_artist=artist)
            track = dict(num=num or str(i + 1), title=title or path.stem, artist=artist,
                         disc=values['disc'] or '1', total_discs=values['total_discs'],
                         total_tracks=values['total_tracks'], duration=duration, source_path=str(path),
                         _original=original, _initial_num=num or str(i + 1), _initial_title=title or path.stem)
            if not error:
                info = audio.info
                track['_audio_specs'] = dict(codec=str(getattr(info, 'codec', path.suffix.lstrip('.'))),
                    sample_rate=getattr(info, 'sample_rate', 0), bits_per_sample=getattr(info, 'bits_per_sample', 0),
                    channels=getattr(info, 'channels', 0))
            if error:
                track.update(_skip=True, read_error=error)
            tracks.append(track)
        first = next((t['_original'] for t in tracks if not t.get('_skip')), dict.fromkeys(ALBUM_FIELDS, ''))
        meta = dict(first)
        for key in ('num', 'title', 'track_artist'):
            meta.pop(key, None)
        meta.update(source='Local Files', cover_path=None, cover_action='keep', tracks=tracks)
        meta['disc'] = meta.get('disc') or '1'
        meta['_loaded_values'] = {k: meta.get(k, '') for k in ALBUM_FIELDS}
        if len({(t['_original']['album'], t['disc']) for t in tracks if not t.get('_skip')}) > 1:
            self.log('載入資料包含不同專輯或碟號；未修改的專輯欄位將保留各檔原值。')
        return meta

    def plan_local_files(self, filepaths, metadata, rename=False, conflict='skip', filename_template=DEFAULT_FILENAME_TEMPLATE):
        validate_metadata(metadata)
        if rename: validate_filename_template(filename_template)
        if conflict not in ('skip', 'number') or len(filepaths) != len(metadata['tracks']):
            raise ValueError('檔案與曲目數不符，請重新核對曲目對應')
        sources = [Path(p).resolve() for p in filepaths]
        if len({str(p).casefold() for p in sources}) != len(sources):
            raise ValueError('不可重複選取同一檔案')
        tracks = metadata['tracks']
        bound = {str(Path(t['source_path']).resolve()).casefold(): t for t in tracks if t.get('source_path')}
        if bound:
            if len(bound) != len(sources) or set(bound) != {str(p).casefold() for p in sources}:
                raise ValueError('曲目與原始檔對應已變更，請重新載入')
            tracks = [bound[str(p).casefold()] for p in sources]
        rows = []
        for given, source, track in zip(filepaths, sources, tracks):
            if Path(given).is_symlink() or not source.is_file():
                raise ValueError(f'來源不是一般檔案或為連結：{given}')
            if source.suffix.lower()[1:] not in FORMATS:
                raise ValueError(f'不支援的格式：{source.name}')
            target = source
            if rename and not track.get('_skip'):
                target = contained_path(source.parent, format_track_filename(filename_template, filename_values(metadata, track), source.suffix))
            update = tag_update_plan(metadata, track)
            tag_write = bool(update['changed'] or not update['keep_num'] or not update['keep_disc'] or update['action'] != 'keep')
            unchanged = not tag_write and str(target) == str(source)
            skipped = track.get('_skip') or unchanged
            if not skipped and not source.stat().st_mode & stat.S_IWRITE:
                raise ValueError(f'來源是唯讀檔案，請先解除唯讀：{source.name}')
            rows.append({'source': str(source), 'target': str(target), 'track': copy.deepcopy(track),
                         'tag_write': tag_write, 'status': 'skipped' if skipped else 'pending',
                         'reason': (track.get('read_error', '保留原資訊') if track.get('_skip') else '內容未變更') if skipped else ''})
        reserved = set()
        all_sources = {r['source'].casefold() for r in rows if r['status'] == 'pending'}
        duplicates = {r['target'].casefold() for r in rows
                      if sum(x['target'].casefold() == r['target'].casefold() and x['status'] == 'pending' for x in rows) > 1}
        for row in rows:
            if row['status'] != 'pending':
                continue
            target = Path(row['target'])
            collision = (str(target).casefold() in reserved or
                         (target.exists() and str(target).casefold() not in all_sources) or
                         str(target).casefold() in duplicates)
            if collision and conflict == 'number':
                n = 2
                while str(target).casefold() in reserved or (target.exists() and str(target).casefold() != row['source'].casefold()):
                    target = contained_path(target.parent, f"{Path(row['target']).stem} ({n}){target.suffix}")
                    n += 1
                row['target'] = str(target)
            elif collision:
                row.update(status='skipped', reason='目的檔同名或多首使用相同名稱')
                continue
            reserved.add(row['target'].casefold())
        # 某首被略過後，其他歌曲也不能覆蓋它仍佔用的來源名稱。
        while True:
            blocked = {r['source'].casefold() for r in rows if r['status'] == 'skipped'}
            changed = False
            for row in rows:
                if row['status'] == 'pending' and row['target'].casefold() in blocked:
                    row.update(status='skipped', reason='目的位置為略過項目的原檔')
                    changed = True
            if not changed:
                break
        return rows

    def _audio_info(self, path):
        audio = MutagenFile(path)
        if audio is None or not audio.info.length > 0:
            raise RuntimeError(f'輸出不是有效音訊：{Path(path).name}')
        return audio.info

    def _audio_hash(self, path):
        return self._run_tool([self.ffmpeg_path, '-v', 'error', '-i', str(path), '-map', '0:a:0',
                               '-c:a', 'copy', '-f', 'hash', '-hash', 'sha256', '-']).strip()

    def _verify_edit(self, backup, stage, row, metadata):
        before, after = self._audio_info(backup), self._audio_info(stage)
        hashes = self._run_tool([self.ffmpeg_path, '-v', 'error', '-i', str(backup), '-i', str(stage),
                                 '-map', '0:a:0', '-c:a', 'copy', '-f', 'hash', '-hash', 'sha256', '-',
                                 '-map', '1:a:0', '-c:a', 'copy', '-f', 'hash', '-hash', 'sha256', '-'])
        hashes = re.findall(rb'SHA256=[0-9a-fA-F]{64}', hashes)
        if abs(before.length - after.length) > 0.01 or len(hashes) != 2 or hashes[0] != hashes[1]:
            raise RuntimeError('標籤編輯後音訊內容不一致，已停止提交')
        self._verify_tag_values(stage, row, metadata)

    def _verify_tag_values(self, stage, row, metadata):
        read = self.read_local_metadata([str(stage)])['tracks'][0]
        if read.get('read_error') or read['_original']['title'] != tag_title(metadata, row['track']):
            raise RuntimeError('寫入後的曲名讀回驗證失敗')
        expected = effective_metadata(metadata, row['track'])
        for field in ('artist', 'album', 'year', 'genre'):
            if str(read['_original'].get(field, '')) != str(expected.get(field, '')):
                raise RuntimeError(f'寫入後的 {field} 讀回驗證失敗')
        track = row['track']
        expected_num = (track.get('_original', {}).get('num', '') if keep_missing_number(
            metadata, track, 'num', 'total_tracks', track['num'], expected.get('total_tracks', '')) else str(track['num']))
        if read['_original']['num'] != expected_num or read['artist'] != track.get('artist', ''):
            raise RuntimeError('寫入後曲號或歌曲演出者讀回驗證失敗')
        disc = str(expected.get('disc') or '1')
        expected_disc = (track.get('_original', {}).get('disc', '') if keep_missing_number(
            metadata, track, 'disc', 'total_discs', disc, expected.get('total_discs', '')) else disc)
        if read['_original']['disc'] != expected_disc:
            raise RuntimeError('寫入後碟號讀回驗證失敗')
        for field in ('total_tracks', 'total_discs'):
            if str(read['_original'].get(field, '')) != str(expected.get(field, '')) and track.get('_original'):
                raise RuntimeError(f'寫入後 {field} 讀回驗證失敗')

    def _summary(self, rows, cd=False):
        counts = {key: sum(r['status'] == key for r in rows) for key in ('success', 'failed', 'skipped', 'cancelled')}
        self.last_result = dict(counts, items=copy.deepcopy(rows), backup=self.last_backup)
        if cd:
            consistent = sum(row['status'] == 'success' and row.get('verification', {}).get('double_read') == 'match' for row in rows)
            self.last_result.update(read_consistent=consistent, read_unverified=counts['success']-consistent)
            self.log(f"CD 結果：完成 {counts['success']}（雙次一致 {consistent}、未校驗 {counts['success']-consistent}）、失敗 {counts['failed']}、略過 {counts['skipped']}、取消 {counts['cancelled']}")
        else:
            self.log(f"結果：成功 {counts['success']}、失敗 {counts['failed']}、略過 {counts['skipped']}、取消 {counts['cancelled']}")
        self._report_progress('處理結束', counts['success']+counts['failed']+counts['skipped'], len(rows))

    def process_local_files(self, filepaths, metadata, rename=False, conflict='skip', filename_template=DEFAULT_FILENAME_TEMPLATE):
        if not self._job_lock.acquire(blocking=False):
            raise RuntimeError('已有工作進行中')
        self.running = True
        self.last_backup = None
        transaction = None
        rows = []
        try:
            rows = self.plan_local_files(filepaths, metadata, rename, conflict, filename_template)
            active = [r for r in rows if r['status'] == 'pending']
            if active and not self.stop_flag:
                transaction = FileTransaction(active)
                self.last_backup = str(transaction.path)
                self.log(f'JSON 檔名還原紀錄（不含音檔、標籤及封面備份）：{transaction.path}')
                transaction.prepare(lambda stage, row: self.write_tags(str(stage), metadata, row['track'], stage.suffix.lower()[1:]) if row['tag_write'] else None,
                                    lambda backup, stage, row: self._verify_edit(backup, stage, row, metadata),
                                    lambda: self.stop_flag,
                                    progress=lambda i, n, name: (self.log(f'[{i}/{n}] 正在準備、寫入及驗證：{name}'),
                                                                self._report_progress('標籤寫入／改名', i-1, n, name)))
                if self.stop_flag:
                    raise InterruptedError('已取消，原檔未變更')
                self.log('驗證完成，正在提交整批檔案；此步驟會先完成或還原，再處理取消。')
                transaction.commit()
                for row in active:
                    row['status'] = 'success'
                self._report_progress('完成', len(active), len(active))
                if transaction.data.get('cleanup_pending'):
                    self.log('寫入已完成，但部分暫存工作檔無法清除，仍佔用空間；位置已記錄於 JSON 的 cleanup_pending，請保留紀錄後檢查。')
            else:
                for row in active:
                    row['status'] = 'cancelled'
        except Exception as exc:
            status = 'cancelled' if isinstance(exc, InterruptedError) else 'failed'
            for row in rows:
                if row['status'] == 'pending':
                    row.update(status=status, reason=str(exc))
            if transaction:
                current = transaction.path.read_text(encoding='utf-8')
                import json
                if json.loads(current)['status'] in ('preparing', 'prepared'):
                    transaction.abandon(status)
            self.log(f'作業未完成：{exc}')
            if not rows:
                raise
        finally:
            self._summary(rows)
            self.running = False
            self._job_lock.release()
        paths = {r['source'].casefold(): r['target'] if r['status'] == 'success' else r['source'] for r in rows}
        return [paths[str(Path(p).resolve()).casefold()] for p in filepaths]

    def plan_rip(self, drive, output_root, target_fmt, metadata, conflict='skip', filename_template=DEFAULT_FILENAME_TEMPLATE, encoding_options=None):
        validate_metadata(metadata)
        validate_encoding(target_fmt, encoding_options)
        encoder_arguments(target_fmt, encoding_options, dict(sample_rate=44100, channels=2, bits_per_sample=16))
        validate_filename_template(filename_template)
        if target_fmt not in FORMAT_SETTINGS or conflict not in ('skip', 'number'):
            raise ValueError('不支援的格式或衝突策略')
        if not re.fullmatch(r'[A-Za-z]:\\?', str(drive)):
            raise ValueError('請選擇有效的光碟機代號')
        output_root = Path(output_root).expanduser().resolve()
        parts = [target_fmt, sanitize_filename(metadata.get('artist', '')), sanitize_filename(metadata.get('album', ''))]
        if int(metadata.get('total_discs', '1') or '1') > 1:
            parts.append('CD' + str(positive(metadata.get('disc'), '碟號')))
        destination = contained_path(output_root, *parts)
        rows, used, nums = [], set(), set()
        for track in metadata['tracks']:
            if track.get('_skip'):
                continue
            num = positive(track.get('num'), '曲號')
            if num > 99 or num in nums:
                raise ValueError('CD 曲號必須介於 1–99 且不得重複')
            nums.add(num)
            target = contained_path(destination, format_track_filename(filename_template, filename_values(metadata, track), PROFILES[target_fmt][1]))
            row = {'source': f'{drive} Track {num}', 'target': str(target), 'track': copy.deepcopy(track), 'status': 'pending', 'reason': ''}
            row['encoding_args'] = encoder_arguments(target_fmt, encoding_options, dict(sample_rate=44100, channels=2, bits_per_sample=16))
            if conflict == 'number':
                original, n = target, 2
                while target.exists() or str(target).casefold() in used:
                    target = contained_path(destination, f'{original.stem} ({n}){original.suffix}')
                    n += 1
                row['target'] = str(target)
            elif target.exists() or str(target).casefold() in used:
                row.update(status='skipped', reason='目的檔已存在')
            used.add(row['target'].casefold())
            rows.append(row)
        return rows

    @staticmethod
    def read_disc_toc(drive):
        from metadata import DiscIDWrapper
        reader = DiscIDWrapper()
        try:
            if not reader.read_drive(drive):
                raise RuntimeError('無法讀取音樂 CD TOC；請確認已放片且裝置就緒，尚不能判定光碟損壞')
            return reader.get_toc()
        finally:
            reader.close()

    def _check_disc_toc(self, drive, expected):
        current = self.read_disc_toc(drive)
        keys = ('first_track', 'last_track', 'offsets', 'leadout', 'musicbrainz_id')
        if any(current.get(key) != expected.get(key) for key in keys):
            raise RuntimeError('光碟已更換或 TOC 改變，已停止目前曲目')

    def _read_verified_cd(self, drive, drive_id, row, wav, encoder, options, toc, rereads=0):
        check = row.setdefault('verification', dict(read='pending', double_read='pending' if options['double_read'] else 'not_requested',
                                                   lossless_compare='not_requested', suspicious_position=None))
        number = int(row['track']['num'])
        expected = track_frames(toc, number) if toc is not None else None
        config_args = getattr(self, '_cd_config_args', [])
        offset = options.get('read_offset_samples', 0) if config_args else 0
        tail_offset = offset if offset > 0 and toc is not None and number == toc['last_track'] else 0
        # 隨附 CDRip 末軌正偏移會少尾端取樣；先以零偏移驗收完整來源，再自行位移與補值。
        if tail_offset: config_args = ['--config=CDRipperProRaw']
        def read_pcm(path, field):
            self._run_tool([self.freac_path]+config_args+['-e', encoder.lower(), '-cd', drive_id,
                            '-t', str(number), '-o', str(path)])
            pcm = wave_fingerprint(path, lambda: self.stop_flag)
            check[field] = pcm
            if expected is not None and (field == 'source_pcm' or tail_offset):
                check['expected_frames'] = expected
                if pcm['frames'] != expected:
                    delta = pcm['frames']-expected
                    raise RuntimeError(f"擷取 PCM 取樣數與實體 CD TOC 不符（預期 {expected:,}，實際 {pcm['frames']:,}，差異 {delta:+,} 取樣）；已停止輸出不完整音檔")
            if tail_offset:
                check[field+'_before_offset'] = pcm
                padded = apply_last_track_offset(path, tail_offset, expected, lambda: self.stop_flag)
                check['offset_padding'] = dict(method='validated_raw_then_software_shift', samples=tail_offset,
                                              tail_silence_frames=padded, raw_backend_offset=0)
                pcm = wave_fingerprint(path, lambda: self.stop_flag)
                check[field] = pcm
                if pcm['frames'] != expected: raise RuntimeError('偏移處理後 PCM 長度與 TOC 不符')
            return pcm
        if toc is not None: self._check_disc_toc(drive, toc)
        started = time.monotonic()
        pcm = read_pcm(wav, 'source_pcm')
        check['read_seconds'] = round(time.monotonic()-started, 3)
        if toc is not None:
            self._check_disc_toc(drive, toc)
        check['read'] = 'completed'
        if options['double_read']:
            self.log(f"正在第二次讀取第 {row['track']['num']} 軌（比較重現性，非資料庫驗證）")
            second = wav.with_name('test.wav')
            check_space(wav.parent, pcm['bytes']*(2 if tail_offset else 1)+64*1024*1024)
            check['test_pcm'] = read_pcm(second, 'test_pcm')
            if toc is not None: self._check_disc_toc(drive, toc)
            matches = all(check['test_pcm'][key] == pcm[key] for key in ('frames', 'sha256'))
            check['double_read'] = 'match' if matches else 'mismatch'
            if not matches:
                check['suspicious_position'] = first_pcm_difference(wav, second, lambda: self.stop_flag)
                second.unlink()
                check['extra_reads'] = []
                for attempt in range(rereads):
                    if self.stop_flag: raise InterruptedError('已取消額外重讀')
                    self.log(f"第 {row['track']['num']} 軌不一致，額外重讀 {attempt+1}/{rereads}（實驗）")
                    self._check_disc_toc(drive, toc)
                    extra = read_pcm(second, 'extra_pcm')
                    check['extra_reads'].append(extra)
                    self._check_disc_toc(drive, toc)
                    second.unlink()
                raise RuntimeError('雙次讀取 PCM 不一致，未發布音檔；請重讀或換光碟機交叉確認')
            second.unlink()
        return pcm

    def _compare_cd_encoding(self, encoded, profile, options, row):
        check = row['verification']
        if not options['lossless_compare']: return
        specs = self.audio_specs(encoded)
        if profile not in ('flac', 'm4a', 'wav') or (specs['sample_rate'], specs['channels'], specs['bits_per_sample']) != (44100, 2, 16) or specs['floating_point']:
            check.update(lossless_compare='not_applicable', lossless_reason='有損編碼或音訊規格已變更，不適用原始 CD PCM 完全比對')
            return
        check['lossless_compare'] = 'pending'
        output = self._run_tool([self.ffmpeg_path, '-v', 'error', '-xerror', '-i', str(encoded), '-map', '0:a:0',
                                 '-c:a', 'pcm_s16le', '-f', 'hash', '-hash', 'sha256', '-'])
        match = re.fullmatch(rb'SHA256=([a-fA-F0-9]{64})\s*', output)
        if not match: raise RuntimeError('無法取得無損輸出的 PCM 校驗碼')
        check['output_pcm'] = dict(format='s16le', sha256=match[1].decode('ascii').lower())
        same = check['output_pcm']['sha256'] == check['source_pcm']['sha256']
        check['lossless_compare'] = 'match' if same else 'mismatch'
        if not same: raise RuntimeError('無損輸出的 PCM 與擷取來源不一致，未發布音檔')

    def _finish_cd_report(self, report, options):
        report['finished_utc'] = datetime.now(timezone.utc).isoformat()
        report['device_identity'] = getattr(self, '_last_drive_identity', None)
        report['result'] = copy.deepcopy(self.last_result)
        self.last_result['verification_report'] = report
        if options['report']:
            try:
                paths = save_report(report, user_data_dir()/'reports/cd')
                self.last_result['report_paths'] = paths
                self.log('CD 校驗報告已保存：'+paths[0])
            except (OSError, ValueError, TypeError) as exc:
                self.last_result['report_error'] = str(exc)
                self.log(f'音檔結果已保留，但校驗報告未完整保存：{exc}；可從工作結果重新匯出')

    def start_rip(self, drive, output_root, target_fmt, metadata=None, freac_encoder='sndfile', auto_eject=True, conflict='skip', filename_template=DEFAULT_FILENAME_TEMPLATE, encoding_options=None, verification=None, disc_toc=None):
        options = verification_options(verification)
        if disc_toc is not None: validate_toc(disc_toc)
        report = new_report(drive, disc_toc, options, 'rip')
        report['offset'] = dict(status='manual_configured' if options['read_offset_samples'] else 'not_calibrated',
                                samples=options['read_offset_samples'], scope='audio_output', calibrated=False,
                                backend='freac_cdrip', boundary_policy='zero_padding_no_overread', applied=False)
        if not self._job_lock.acquire(blocking=False):
            raise RuntimeError('已有工作進行中')
        self.running = True
        self.last_backup = None
        self._last_drive_identity = None
        self._last_freac_drive_name = None
        readers = ExitStack()
        rows = []
        try:
            if freac_encoder.lower() not in ('sndfile', 'sndfile-wave'):
                raise ValueError('請選擇 sndfile 或 sndfile-wave 擷取元件')
            rows = self.plan_rip(drive, output_root, target_fmt, metadata, conflict, filename_template, encoding_options)
            drive_id = self._select_drive_id(drive) if any(r['status'] == 'pending' for r in rows) and not self.stop_flag else None
            if drive_id is not None and disc_toc is None:
                disc_toc = validate_toc(self.read_disc_toc(drive))
                report['toc'] = disc_toc
            if drive_id is not None:
                readers.enter_context(cd_read_configuration(self, options['read_offset_samples'], options['read_speed']))
                report['offset']['applied'] = True
                report['read_speed']['configured'] = True
                self.log('CD 讀取倍速：'+read_speed_label(options['read_speed'])+'（已要求後端套用；實際速度依光碟機／光碟決定）')
                self.log(f"擷取讀取偏移：{options['read_offset_samples']:+d} 取樣（手動設定，未自動校正；首尾缺少音訊處補靜音，不超讀）")
            if not options['double_read']:
                self.log('本次未啟用雙次讀取；輸出音檔標示「未校驗」。仍檢查音訊完整性，無損編碼一致不代表 CD 讀取正確。')
            for index, row in enumerate(rows):
                if row['status'] != 'pending':
                    continue
                if self.stop_flag:
                    row['status'] = 'cancelled'
                    continue
                target = Path(row['target'])
                try:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    raw_bytes = track_frames(disc_toc, int(row['track']['num']))*4 if disc_toc is not None else 0
                    copies = 3 if disc_toc is not None and options['double_read'] and options['read_offset_samples'] > 0 and int(row['track']['num']) == disc_toc['last_track'] else 2
                    required = raw_bytes*copies
                    check_space(target.parent, max(64 * 1024 * 1024, required+64*1024*1024))
                    with tempfile.TemporaryDirectory(prefix='.cdripper-', dir=target.parent) as work:
                        wav = Path(work) / 'source.wav'
                        encoded = Path(work) / ('encoded.' + PROFILES[target_fmt][1])
                        self.log(f"正在擷取第 {row['track']['num']} 軌：{row['track']['title']}")
                        self._report_progress('讀取 CD', index, len(rows), row['track']['title'])
                        self._read_verified_cd(drive, drive_id, row, wav, freac_encoder, options, disc_toc)
                        info = self._audio_info(wav)
                        args = encoder_arguments(target_fmt, encoding_options, self.audio_specs(wav))
                        self._report_progress('編碼', index, len(rows), row['track']['title'])
                        self._run_tool([self.ffmpeg_path, '-v', 'error', '-n', '-i', str(wav), '-map', '0:a:0'] +
                                       args + ['-vn', '-map_metadata', '-1', '-progress', 'pipe:1', '-nostats', str(encoded)],
                                       progress=lambda seconds: self._report_progress('編碼', index, len(rows), row['track']['title'], min(seconds / info.length, 1)))
                        output_info = self._audio_info(encoded)
                        if abs(info.length - output_info.length) > max(0.25, info.length * 0.01):
                            raise RuntimeError('輸出音長與擷取結果不一致')
                        self.write_tags(str(encoded), metadata, row['track'], PROFILES[target_fmt][1])
                        self._compare_cd_encoding(encoded, target_fmt, options, row)
                        if row['verification']['lossless_compare'] != 'match':
                            self._run_tool([self.ffmpeg_path, '-v', 'error', '-xerror', '-i', str(encoded), '-map', '0:a:0', '-f', 'null', '-'])
                        if self.stop_flag:
                            raise InterruptedError('已取消')
                        publish(encoded, target)
                        row['status'] = 'success'
                        state = '雙次一致' if row['verification']['double_read'] == 'match' else '未校驗'
                        self.log(f"第 {row['track']['num']} 軌已輸出；CD 讀取：{state}")
                        self._report_progress(state, index + 1, len(rows), row['track']['title'])
                except Exception as exc:
                    row.update(status='cancelled' if isinstance(exc, InterruptedError) else 'failed', reason=str(exc))
                    self.log(f"第 {row['track']['num']} 軌未完成：{exc}")
        except Exception as exc:
            for row in rows:
                if row['status'] == 'pending':
                    row.update(status='cancelled' if isinstance(exc, InterruptedError) else 'failed', reason=str(exc))
            self.log(f'無法開始擷取：{exc}')
            if not rows:
                raise
        finally:
            try:
                try:
                    readers.close()
                except OSError as exc:
                    report['offset']['cleanup_error'] = str(exc)
                    self.log(f'擷取設定暫存未能清除：{exc}')
                self._summary(rows, cd=True)
                self._finish_cd_report(report, options)
                if auto_eject and rows and all(row['status'] == 'success' for row in rows) and not self.stop_flag and not self.last_result.get('report_error'):
                    self.eject_tray(drive)
            finally:
                self.running = False
                self._job_lock.release()
        return self.last_result

    @staticmethod
    def plan_cd_inspection(drive, toc, tracks=None):
        validate_toc(toc)
        tracks = {int(track['num']): track for track in tracks or []}
        rows = []
        for number in range(toc['first_track'], toc['last_track']+1):
            track = dict(num=str(number), title=f'Track {number}')
            track.update(copy.deepcopy(tracks.get(number, {})))
            rows.append(dict(source=f'{drive} Track {number}', target='', track=track,
                             status='skipped' if track.get('_skip') else 'pending', reason=''))
        return rows

    def inspect_cd(self, drive, toc, tracks=None, encoder='sndfile', verification=None, health_settings=None):
        health = health_options(health_settings) if health_settings is not None else None
        options = (dict(report=health['report'], double_read=health['double_read'], lossless_compare=False, read_speed=health['read_speed'])
                   if health else verification_options(verification))
        if not health:
            for key, value in dict(report=True, double_read=True, lossless_compare=False).items():
                if verification is None or key not in verification: options[key] = value
        if encoder not in ('sndfile', 'sndfile-wave'): raise ValueError('不支援的 CD 擷取元件')
        rows = self.plan_cd_inspection(drive, toc, tracks)
        if not self._job_lock.acquire(blocking=False): raise RuntimeError('已有工作進行中')
        self.running, self.last_backup = True, None
        self._last_drive_identity = None
        self._last_freac_drive_name = None
        readers = ExitStack()
        report = new_report(drive, toc, options, 'inspection')
        if health:
            report['health_settings'] = health
            report['offset'] = dict(status='unknown' if health['offset_samples'] is None else 'manual_unvalidated',
                                    samples=health['offset_samples'], scope='offline_checksums_only', calibrated=False)
        try:
            folder = user_data_dir()/'temp'
            folder.mkdir(parents=True, exist_ok=True)
            keep = bool(health and (health['accuraterip'] or health['ctdb']) and all(row['status'] == 'pending' for row in rows))
            references = {}
            if health:
                for kind, parser in (('accuraterip', parse_dbar), ('ctdb', parse_ctdb)):
                    if not health[kind]: continue
                    report[kind] = dict(status='pending' if keep else 'not_full_disc', experimental=True, online_verified=False)
                    data = reference_bytes(health[kind+'_reference'])
                    references[kind] = (data, parser(data, toc))
            sizes = [track_frames(toc, int(row['track']['num']))*4 for row in rows if row['status'] == 'pending']
            check_space(folder, (sum(sizes) if keep else 0)+2*max(sizes, default=0)+64*1024*1024)
            with tempfile.TemporaryDirectory(prefix='cd-inspection-', dir=folder) as work:
                work = Path(work)
                if health and health['hardware_probe'] and not self.stop_flag:
                    command = [sys.executable] if getattr(sys, 'frozen', False) else [sys.executable, str(Path(__file__).resolve().parents[1]/'main.py')]
                    probe = work/'capabilities.json'
                    try:
                        self._run_tool(command+['--health-probe', drive, str(probe), str(toc['offsets'][0]-150)], timeout=25)
                        report['media_quality_scan'] = json.loads(probe.read_text(encoding='utf-8'))
                    except (OSError, ValueError, RuntimeError, TimeoutError) as exc:
                        report['media_quality_scan'] = dict(status='unavailable', reason=str(exc), reliability_validated=False)
                drive_id = self._select_drive_id(drive) if sizes and not self.stop_flag else None
                if drive_id is not None:
                    readers.enter_context(cd_read_configuration(self, 0, options['read_speed']))
                    report['read_speed']['configured'] = True
                    self.log('CD 檢測讀取倍速：'+read_speed_label(options['read_speed'])+'（已要求後端套用；實際速度依光碟機／光碟決定）')
                sources = []
                for index, row in enumerate(rows):
                    if row['status'] != 'pending': continue
                    if self.stop_flag:
                        row['status'] = 'cancelled'
                        continue
                    wav = work/f"track-{row['track']['num']}.wav"
                    try:
                        self._report_progress('CD 讀取檢測', index, len(rows), row['track']['title'])
                        self._read_verified_cd(drive, drive_id, row, wav, encoder, options, toc,
                                               rereads=2 if health and health['reread'] else 0)
                        if self.stop_flag: raise InterruptedError('已取消檢測')
                        row['status'] = 'success'
                        if keep: sources.append(wav)
                        self.log(f"第 {row['track']['num']} 軌完成讀取檢測；未判定為無實體損傷")
                        self._report_progress('檢測完成', index+1, len(rows), row['track']['title'])
                    except Exception as exc:
                        row.update(status='cancelled' if isinstance(exc, InterruptedError) else 'failed', reason=str(exc))
                        self.log(f"第 {row['track']['num']} 軌檢測未完成：{exc}")
                    finally:
                        if not keep: wav.unlink(missing_ok=True)
                if keep:
                    if all(row['status'] == 'success' for row in rows):
                        try:
                            self._report_progress('離線參考比對（實驗）', len(rows)-1, len(rows))
                            report.update(offline_checks(sources, toc, health, references, lambda: self.stop_flag))
                        except (OSError, ValueError, InterruptedError) as exc:
                            for kind in references: report[kind] = dict(status='cancelled' if self.stop_flag else 'error', reason=str(exc), experimental=True, online_verified=False)
                            if isinstance(exc, InterruptedError):
                                for row in rows: row.update(status='cancelled', reason='離線比對已取消，完整健康檢測未完成')
                    else:
                        for kind in references: report[kind] = dict(status='incomplete_or_unstable_read', experimental=True, online_verified=False)
        except Exception as exc:
            for row in rows:
                if row['status'] == 'pending':
                    row.update(status='cancelled' if isinstance(exc, InterruptedError) else 'failed', reason=str(exc))
            if health:
                for kind in ('accuraterip', 'ctdb'):
                    if health[kind] and report.get(kind, {}).get('status') in (None, 'pending'):
                        report[kind] = dict(status='error', reason=str(exc), experimental=True, online_verified=False)
        finally:
            try:
                try:
                    readers.close()
                except OSError as exc:
                    report['read_speed']['cleanup_error'] = str(exc)
                    self.log(f'檢測設定暫存未能清除：{exc}')
                self._summary(rows, cd=True)
                if health:
                    status = ('read_instability_detected' if any(row.get('verification', {}).get('double_read') == 'mismatch' for row in rows)
                              else 'incomplete' if any(row['status'] in ('failed', 'cancelled') for row in rows)
                              else 'not_examined' if not any(row['status'] == 'success' for row in rows)
                              else 'repeatable_only' if options['double_read'] else 'single_read_only')
                    if status in ('repeatable_only', 'single_read_only') and any(report.get(kind, {}).get('status') in ('offline_reference_mismatch', 'error', 'cancelled', 'offset_unknown', 'not_full_disc') for kind in ('accuraterip', 'ctdb')):
                        status = 'advanced_check_inconclusive'
                    if status in ('repeatable_only', 'single_read_only') and health['hardware_probe'] and (report['media_quality_scan'].get('status') != 'capability_reported' or report['media_quality_scan'].get('c2_sample', {}).get('status') == 'unavailable'):
                        status = 'advanced_check_inconclusive'
                    report['health_status'] = self.last_result['health_status'] = status
                self._finish_cd_report(report, options)
            finally:
                self.running = False
                self._job_lock.release()
        return self.last_result

    def plan_conversion(self, filepaths, output_root, target_fmt, metadata, conflict='skip',
                        filename_template=DEFAULT_FILENAME_TEMPLATE, encoding_options=None):
        validate_metadata(metadata)
        options = validate_encoding(target_fmt, encoding_options)
        validate_filename_template(filename_template)
        if conflict not in ('skip', 'number') or len(filepaths) != len(metadata['tracks']):
            raise ValueError('檔案數量或衝突策略不正確')
        sources = [Path(p).resolve() for p in filepaths]
        if len({str(p).casefold() for p in sources}) != len(sources): raise ValueError('不可重複加入相同來源')
        bound = {str(Path(t['source_path']).resolve()).casefold(): t for t in metadata['tracks'] if t.get('source_path')}
        if len(bound) != len(sources) or set(bound) != {str(p).casefold() for p in sources}:
            raise ValueError('曲目與來源路徑不符，請重新載入')
        rows, used = [], set()
        for given, source in zip(filepaths, sources):
            track = bound[str(source).casefold()]
            if Path(given).is_symlink() or not source.is_file() or source.suffix.lower().lstrip('.') not in FORMATS:
                raise ValueError(f'來源不是支援的音檔：{source.name}')
            current = effective_metadata(metadata, track)
            destination = contained_path(Path(output_root).expanduser().resolve(), target_fmt,
                                         sanitize_filename(current.get('artist') or '未填演出者'),
                                         sanitize_filename(current.get('album') or '未填專輯'))
            if int(current.get('total_discs') or 1) > 1:
                destination = contained_path(destination, 'CD' + str(current.get('disc') or 1))
            target = contained_path(destination, format_track_filename(filename_template, filename_values(metadata, track), PROFILES[target_fmt][1]))
            row = dict(source=str(source), target=str(target), track=copy.deepcopy(track), status='pending', reason='', warnings=[])
            if track.get('_skip'):
                row.update(status='skipped', reason='未選取處理')
                rows.append(row)
                continue
            specs = self.audio_specs(source)
            row['source_specs'] = specs
            row['encoding_args'] = encoder_arguments(target_fmt, options, specs)
            if specs.get('floating_point'):
                row['warnings'].append('來源為浮點 PCM；目前 WAV／FLAC／ALAC 輸出為整數 PCM，超出範圍的訊號可能削波')
            if specs['lossy']:
                row['warnings'].append('來源為有損音訊；轉為無損不會恢復細節，再次有損編碼可能降低品質')
            if options['sample_rate'] and options['sample_rate'] > specs['sample_rate']:
                row['warnings'].append('升頻不會增加原始音訊細節')
            if options['bit_depth'] and specs['bits_per_sample'] and options['bit_depth'] > specs['bits_per_sample']:
                row['warnings'].append('增加位元深度不會恢復已失去的細節')
            original, n = target, 2
            while target.exists() or str(target).casefold() in used or str(target).casefold() in {str(p).casefold() for p in sources}:
                if conflict == 'skip':
                    row.update(status='skipped', reason='目的檔已存在或與來源相同')
                    break
                target = contained_path(destination, f'{original.stem} ({n}){original.suffix}')
                n += 1
            row['target'] = str(target)
            used.add(str(target).casefold())
            rows.append(row)
        return rows

    def convert_local_files(self, filepaths, output_root, target_fmt, metadata, conflict='skip',
                            filename_template=DEFAULT_FILENAME_TEMPLATE, encoding_options=None):
        if not self._job_lock.acquire(blocking=False): raise RuntimeError('已有工作進行中')
        self.running, self.last_backup = True, None
        rows = []
        try:
            options = validate_encoding(target_fmt, encoding_options)
            rows = self.plan_conversion(filepaths, output_root, target_fmt, metadata, conflict, filename_template, options)
            for index, row in enumerate(rows):
                if row['status'] != 'pending': continue
                if self.stop_flag:
                    row['status'] = 'cancelled'
                    continue
                source, target = Path(row['source']), Path(row['target'])
                try:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    specs = row['source_specs']
                    check_space(target.parent, max(source.stat().st_size, int(specs['duration'] * specs['sample_rate'] * specs['channels'] * 4)))
                    before = digest(source)
                    with tempfile.TemporaryDirectory(prefix='.cdripper-', dir=target.parent) as work:
                        encoded = Path(work) / ('encoded.' + PROFILES[target_fmt][1])
                        self.log(f'正在轉換：{source.name} → {target.name}；來源保留')
                        self._report_progress('編碼', index, len(rows), source.name)
                        self._run_tool([self.ffmpeg_path, '-v', 'error', '-n', '-i', str(source), '-map', '0:a:0',
                                        '-vn', '-map_metadata', '0'] + row['encoding_args'] +
                                       ['-progress', 'pipe:1', '-nostats', str(encoded)],
                                       progress=lambda seconds: self._report_progress('編碼', index, len(rows), source.name, min(seconds / specs['duration'], 1)))
                        copy_tags_and_pictures(source, encoded)
                        self.write_tags(str(encoded), metadata, row['track'], PROFILES[target_fmt][1])
                        output = self.audio_specs(encoded)
                        if abs(output['duration'] - specs['duration']) > max(0.25, specs['duration'] * 0.01):
                            raise RuntimeError('輸出音長與來源不一致')
                        for field in ('sample_rate', 'channels'):
                            expected = options[field] or specs[field]
                            if output[field] != expected: raise RuntimeError(f'輸出 {field} 與設定不符')
                        if target_fmt == 'm4a' and output['codec'] != 'alac': raise RuntimeError('輸出不是 ALAC')
                        if target_fmt == 'aac' and not output['lossy']: raise RuntimeError('輸出不是 AAC')
                        if target_fmt in ('flac', 'm4a', 'wav'):
                            depth = options['bit_depth'] or specs['bits_per_sample'] or 16
                            if target_fmt != 'wav': depth = 16 if depth <= 16 else 24
                            if output['bits_per_sample'] != depth: raise RuntimeError('輸出位元深度與設定不符')
                        self._verify_tag_values(encoded, row, metadata)
                        self._report_progress('驗證', index, len(rows), source.name, 0.95)
                        self._run_tool([self.ffmpeg_path, '-v', 'error', '-i', str(encoded), '-map', '0:a:0', '-f', 'null', '-'])
                        if before != digest(source): raise RuntimeError('來源在轉換期間被修改，已停止發布')
                        if self.stop_flag: raise InterruptedError('已取消')
                        publish(encoded, target)
                        row['status'] = 'success'
                        self._report_progress('完成', index + 1, len(rows), source.name)
                except Exception as exc:
                    row.update(status='cancelled' if isinstance(exc, InterruptedError) else 'failed', reason=str(exc))
                    self.log(f'{source.name} 未完成：{exc}')
        except Exception as exc:
            for row in rows:
                if row['status'] == 'pending': row.update(status='failed', reason=str(exc))
            if not rows: raise
        finally:
            self._summary(rows)
            self.running = False
            self._job_lock.release()
        return self.last_result

    def write_tags(self, filepath, meta, track, fmt):
        current = effective_metadata(meta, track)
        validate_metadata(dict(current, tracks=[track]))
        update = tag_update_plan(meta, track)
        num, total, disc, discs = (update[k] for k in ('num', 'total', 'disc', 'discs'))
        keep_num, keep_disc = update['keep_num'], update['keep_disc']
        pair = lambda value, count: f'{value}/{count}' if count else value
        fields = update['fields']
        def changed(key):
            return key in update['changed']
        action = update['action']
        cover, mime = None, None
        if action == 'replace_front':
            with Image.open(meta['cover_path']) as image:
                image.verify()
                if image.format not in ('PNG', 'JPEG'):
                    raise ValueError('封面只支援 PNG 或 JPEG')
                mime = 'image/png' if image.format == 'PNG' else 'image/jpeg'
            cover = Path(meta['cover_path']).read_bytes()
        try:
            if fmt == 'm4a':
                audio = MP4(filepath)
                if audio.tags is None:
                    audio.add_tags()
                for key, tag in [('title', '\xa9nam'), ('artist', '\xa9ART'), ('albumartist', 'aART'),
                                 ('album', '\xa9alb'), ('date', '\xa9day'), ('genre', '\xa9gen')]:
                    if not changed(key): continue
                    if fields[key]:
                        audio[tag] = [str(fields[key])]
                    else:
                        audio.pop(tag, None)
                if not keep_num: audio['trkn'] = [(int(num), int(total or 0))]
                if not keep_disc: audio['disk'] = [(int(disc), int(discs or 0))]
                if action != 'keep':
                    pictures = list(audio.get('covr', []))[1:]
                    if cover:
                        pictures.insert(0, MP4Cover(cover, imageformat=MP4Cover.FORMAT_PNG if mime == 'image/png' else MP4Cover.FORMAT_JPEG))
                    if pictures:
                        audio['covr'] = pictures
                    else:
                        audio.pop('covr', None)
                audio.save()
            elif fmt == 'flac':
                audio = FLAC(filepath)
                for key, value in fields.items():
                    if not changed(key): continue
                    if value:
                        audio[key] = str(value)
                    else:
                        audio.pop(key, None)
                if not keep_num: audio['tracknumber'] = num
                if not keep_disc: audio['discnumber'] = disc
                for key, value in [('tracktotal', total), ('totaltracks', total), ('disctotal', discs), ('totaldiscs', discs)]:
                    if (key in ('tracktotal', 'totaltracks') and keep_num) or (key in ('disctotal', 'totaldiscs') and keep_disc):
                        continue
                    if value:
                        audio[key] = str(value)
                    else:
                        audio.pop(key, None)
                if action != 'keep':
                    others = [p for p in audio.pictures if p.type != 3]
                    audio.clear_pictures()
                    for picture in others:
                        audio.add_picture(picture)
                    if cover:
                        picture = Picture()
                        picture.type, picture.desc, picture.mime, picture.data = 3, 'Front Cover', mime, cover
                        audio.add_picture(picture)
                audio.save()
            elif fmt in ('mp3', 'wav'):
                audio = MutagenFile(filepath) if fmt == 'mp3' else WAVE(filepath)
                if audio.tags is None:
                    audio.add_tags()
                tags = audio.tags
                for name, frame in [('title', TIT2), ('artist', TPE1), ('albumartist', TPE2),
                                    ('album', TALB), ('date', TDRC), ('genre', TCON)]:
                    if not changed(name): continue
                    tags.delall(frame.__name__)
                    if fields[name]:
                        tags.add(frame(encoding=3, text=[str(fields[name])]))
                if not keep_num: tags.add(TRCK(encoding=3, text=[pair(num, total)]))
                if not keep_disc: tags.add(TPOS(encoding=3, text=[pair(disc, discs)]))
                if action != 'keep':
                    others = [p for p in tags.getall('APIC') if p.type != 3]
                    tags.delall('APIC')
                    for picture in others:
                        tags.add(picture)
                    if cover:
                        tags.add(APIC(encoding=3, mime=mime, type=3, desc='Front Cover', data=cover))
                if fmt == 'mp3':
                    audio.save(v2_version=3 if tags.version[1] == 3 else 4)
                else:
                    audio.save()
            else:
                raise ValueError('不支援的音檔格式')
        except Exception as exc:
            raise RuntimeError(f'標籤寫入失敗 ({Path(filepath).name})：{exc}') from exc

    def eject_tray(self, drive):
        try:
            alias = 'cdripper_' + drive[0]
            ctypes.windll.winmm.mciSendStringW(f'open {drive[:2]} type cdaudio alias {alias}', None, 0, None)
            ctypes.windll.winmm.mciSendStringW(f'set {alias} door open', None, 0, None)
            ctypes.windll.winmm.mciSendStringW(f'close {alias}', None, 0, None)
        except OSError as exc:
            self.log(f'無法退出光碟：{exc}')
