import os
import sys
import time
import ctypes
import urllib.request
import urllib.parse
import subprocess
import requests
import urllib3
import json
import copy
import math
import hashlib
import uuid
import threading
from pathlib import Path
from io import BytesIO
from PIL import Image
from fractions import Fraction
from mutagen import File as MutagenFile
import re
from musicbrainzngs import mbxml
from musicbrainzngs.musicbrainz import LUCENE_SPECIAL
from ctypes import c_char_p, c_int, c_void_p
from utils import resource_path, user_data_dir, get_cd_drives, load_settings
from config import DISCID_DLL, UA_APP, UA_VER, UA_CONTACT
from networking import get as http_get, query_context, check_cancelled, wait as cancellable_wait, contact_allowed

ENABLE_DEBUG_LOG = False
COVER_FORMATS = ('JPEG', 'PNG')  # 只接受這兩種封面格式（也限制 Pillow 使用的解碼器）


class MusicBrainzAPI:
    """MusicBrainz WS/2 查詢。

    不直接使用 musicbrainzngs 的連線：該套件沒有逾時設定、遇到 503／逾時會重試 8 次並逐次加長等待，
    而且整段請求都在全域鎖內執行，網路不穩時會讓查詢無限期卡在「正在搜尋 MusicBrainz」且無法取消。
    這裡改用 networking.get（有逾時、可取消、最多重試一次），只沿用 musicbrainzngs 的 XML 解析，
    回傳格式與 musicbrainzngs 相同。
    """
    ROOT = 'https://musicbrainz.org/ws/2'
    TIMEOUT = (5, 12)
    _lock = threading.Lock()
    _next_slot = 0.0

    @classmethod
    def _throttle(cls):
        # MusicBrainz 限制每秒 1 次；只在計算時段時持鎖，等待本身可被取消。
        with cls._lock:
            now = time.monotonic()
            slot = max(now, cls._next_slot)
            cls._next_slot = slot + 1.0
        cancellable_wait(slot - now)

    @classmethod
    def _request(cls, path, params):
        cls._throttle()
        response = http_get(f'{cls.ROOT}/{path}', params=params, timeout=cls.TIMEOUT)
        try:
            if response.status_code == 404:
                return {}
            response.raise_for_status()
            return mbxml.parse_message(response.content)
        finally:
            response.close()

    @classmethod
    def get_releases_by_discid(cls, discid, includes=()):
        params = {'inc': ' '.join(includes)} if includes else {}
        return cls._request(f'discid/{urllib.parse.quote(discid, safe="")}', params)

    @classmethod
    def get_release_by_id(cls, release_id, includes=()):
        params = {'inc': ' '.join(includes)} if includes else {}
        return cls._request(f'release/{urllib.parse.quote(release_id, safe="")}', params)

    @classmethod
    def search_releases(cls, limit=None, **fields):
        parts = []
        for key, value in fields.items():
            value = re.sub(LUCENE_SPECIAL, r'\\\1', str(value or '')).lower()
            if value: parts.append(f'{key}:({value})')
        if not parts:
            return {}
        params = {'query': ' '.join(parts)}
        if limit: params['limit'] = str(limit)
        return cls._request('release', params)


def suggest_local_mapping(local, candidate):
    """只根據明確的原曲號與碟號建議，不以檔案數截斷專輯。"""
    suggestions = []
    for track in local['tracks']:
        original = track.get('_original', {})
        num = original.get('num') or (track.get('num') if not original else '')
        disc = original.get('disc') or track.get('disc', '1')
        matches = [i for i, song in enumerate(candidate['tracks'])
                   if str(song.get('num')) == str(num)
                   and str(song.get('disc', candidate.get('disc', '1'))) == str(disc)]
        suggestions.append(matches[0] if len(matches) == 1 and not track.get('_skip') else None)
    return suggestions


def apply_local_mapping(local, candidate, indices):
    if len(indices) != len(local['tracks']):
        raise ValueError('每個檔案都必須有對應或明確保留原資訊')
    chosen = [index for index in indices if index is not None]
    if len(chosen) != len(set(chosen)):
        raise ValueError('同一首候選曲目不可重複套用到多個檔案')
    result = copy.deepcopy(candidate)
    result.update(_loaded_values=copy.deepcopy(local.get('_loaded_values', {})), _apply_album_fields=True)
    result['tracks'] = []
    for track, index in zip(local['tracks'], indices):
        if index is None:
            mapped = copy.deepcopy(track)
            mapped['_skip'] = True
        else:
            if not isinstance(index, int) or not 0 <= index < len(candidate['tracks']):
                raise ValueError('候選曲目索引不正確')
            if track.get('read_error'):
                raise ValueError('無法讀取的音檔不能套用資料，請保留原資訊')
            mapped = copy.deepcopy(candidate['tracks'][index])
            for key in ('source_path', '_original', '_initial_num', '_initial_title', 'duration', '_audio_specs'):
                if key in track:
                    mapped[key] = copy.deepcopy(track[key])
            mapped.update(disc=str(mapped.get('disc', candidate.get('disc', '1'))),
                          total_discs=str(candidate.get('total_discs', '1')),
                          total_tracks=str(candidate.get('total_tracks') or len(candidate['tracks'])))
        result['tracks'].append(mapped)
    return result

def get_base_path():
    return str(user_data_dir())

def log_error(msg):
    if not ENABLE_DEBUG_LOG: return
    log_path = os.path.join(get_base_path(), "debug_log.txt")
    try:
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except: pass

class DiscIDWrapper:
    def __init__(self, dll_name=DISCID_DLL):
        self.dll_path = resource_path(os.path.join("tools", dll_name))
        self.lib = None
        try:
            self.lib = ctypes.cdll.LoadLibrary(self.dll_path)
            self.lib.discid_new.restype = c_void_p
            self.lib.discid_free.argtypes = [c_void_p]
            self.lib.discid_read_sparse.argtypes = [c_void_p, c_char_p, c_int]; self.lib.discid_read_sparse.restype = c_int
            self.lib.discid_get_id.argtypes = [c_void_p]; self.lib.discid_get_id.restype = c_char_p
            self.lib.discid_get_freedb_id.argtypes = [c_void_p]; self.lib.discid_get_freedb_id.restype = c_char_p
            self.lib.discid_get_first_track_num.argtypes = [c_void_p]; self.lib.discid_get_first_track_num.restype = c_int
            self.lib.discid_get_last_track_num.argtypes = [c_void_p]; self.lib.discid_get_last_track_num.restype = c_int
            self.lib.discid_get_track_offset.argtypes = [c_void_p, c_int]; self.lib.discid_get_track_offset.restype = c_int
            self.lib.discid_get_sectors.argtypes = [c_void_p]; self.lib.discid_get_sectors.restype = c_int
            self.disc = self.lib.discid_new()
        except Exception as e:
            self.lib = None; log_error(f"DiscID Init Error: {e}")

    def read_drive(self, drive_letter):
        if not self.lib: return False
        drive_str = drive_letter if ":" in drive_letter else f"{drive_letter}:"
        try: return self.lib.discid_read_sparse(self.disc, drive_str.encode('utf-8'), 0) != 0
        except: return False

    def close(self):
        if self.lib and getattr(self, 'disc', None):
            self.lib.discid_free(self.disc)
            self.disc = None

    def get_mb_discid(self): return self.lib.discid_get_id(self.disc).decode('utf-8') if self.lib else None

    def get_track_count(self):
        if not self.lib: return 0
        try: return self.lib.discid_get_last_track_num(self.disc) - self.lib.discid_get_first_track_num(self.disc) + 1
        except: return 0

    def get_toc(self):
        from verification import validate_toc
        if not self.lib: raise RuntimeError('無法載入光碟 TOC 元件')
        first = self.lib.discid_get_first_track_num(self.disc)
        last = self.lib.discid_get_last_track_num(self.disc)
        if not 1 <= first <= last <= 99: raise ValueError('光碟沒有有效音訊軌')
        toc = dict(first_track=first, last_track=last,
                   offsets=[self.lib.discid_get_track_offset(self.disc, n) for n in range(first, last+1)],
                   leadout=self.lib.discid_get_sectors(self.disc), musicbrainz_id=self.get_mb_discid(),
                   source='libdiscid physical audio TOC')
        return validate_toc(toc)

    def get_freedb_data(self):
        if not self.lib: return None
        try:
            fid = self.lib.discid_get_freedb_id(self.disc).decode('utf-8')
            first = self.lib.discid_get_first_track_num(self.disc); last = self.lib.discid_get_last_track_num(self.disc)
            return {"discid": fid, "track_count": str(last - first + 1), "offsets": [str(self.lib.discid_get_track_offset(self.disc, i)) for i in range(first, last + 1)], "seconds": str(self.lib.discid_get_sectors(self.disc) // 75)}
        except: return None

class CDDBQueryEngine:
    def __init__(self, server_url, name):
        self.server_url = server_url; self.name = name

    def _params(self, command):
        # 只有 GnuDB（HTTPS）收到聯絡信箱；舊 FreeDB 伺服器走未加密 HTTP，一律匿名。
        contact = (load_settings().get('metadata_contact') or UA_CONTACT) if contact_allowed(self.server_url) else ''
        identity = ' '.join(contact.split('@', 1)) if '@' in contact and not any(c.isspace() for c in contact) else 'anonymous localhost'
        return {'cmd': command, 'hello': f'{identity} CDRipperPro {UA_VER}', 'proto': '6'}
    
    def _read_details(self, category, disc_id):
        try:
            read_cmd = f"cddb read {category} {disc_id}"
            read_params = self._params(read_cmd)
            read_url = f"{self.server_url}?{urllib.parse.urlencode(read_params)}"
            resp = http_get(read_url, timeout=5)
            resp.raise_for_status()
            raw_data = resp.content
            decoded_text = ""
            # 將 euc-jp (日文 CDDB 常用), cp932 (加強版 Shift-JIS) 納入優先清單
            for enc in ['utf-8', 'euc-jp', 'cp932', 'big5', 'gbk', 'euc-kr', 'cp1252', 'iso-8859-1']:
                try: 
                    decoded_text = raw_data.decode(enc, errors='strict')
                    break
                except: continue
            return self.parse_entry(decoded_text)
        except: return None

    def query(self, disc_data, log_func):
        if not disc_data: return []
        cmd_arg = f"cddb query {disc_data['discid']} {disc_data['track_count']} {' '.join(disc_data['offsets'])} {disc_data['seconds']}"
        params = self._params(cmd_arg)
        query_url = f"{self.server_url}?{urllib.parse.urlencode(params)}"
        results = []
        try:
            resp = http_get(query_url, timeout=5)
            resp.raise_for_status()
            content = resp.text
            parts = content.split()
            if not parts: return []
            try: code = int(parts[0])
            except: return []
            
            if code == 200: 
                cat, disc_id = parts[1], parts[2]
                if info := self._read_details(cat, disc_id): results.append(info)
            elif code in (210, 211):
                lines = content.strip().split('\n')
                matches = [line for line in lines[1:] if line.strip()][:5]
                for line in matches:
                    try:
                        m_parts = line.split()
                        if len(m_parts) >= 2:
                            cat, disc_id = m_parts[0], m_parts[1]
                            if info := self._read_details(cat, disc_id): results.append(info)
                    except: continue
            elif code != 202:
                log_func(f"  ⚠️ {self.name}: {content.splitlines()[0][:180]}")
            return results
        except Exception as e:
            log_func(f"  ⚠️ {self.name} 查詢失敗: {e}"); return []

    def search(self, artist, album, log_func, track_count=None):
        """GnuDB 的關鍵字搜尋擴充；不對舊式 FreeDB 伺服器送出此命令。"""
        if not (artist or album):
            return []
        params = self._params('search')
        params.update(artist=artist, album=album)
        results = []
        try:
            response = http_get(self.server_url, params=params, timeout=8)
            response.raise_for_status()
            lines = response.text.splitlines()
            if lines and lines[0].startswith('220') and track_count:
                # 專輯名稱較常見時，依已載入的軌數縮小過多的搜尋結果。
                params['tracks'] = str(track_count)
                response = http_get(self.server_url, params=params, timeout=8)
                response.raise_for_status()
                lines = response.text.splitlines()
            if not lines:
                return []
            if lines[0].split()[0] not in ('200', '210', '211'):
                if not lines[0].startswith('202'):
                    log_func(f"  ⚠️ {self.name} 關鍵字搜尋: {lines[0][:180]}")
                return []
            for line in [line for line in lines[1:] if len(line.split()) >= 2][:3]:
                parts = line.split()
                if len(parts) < 2:
                    continue
                if info := self._read_details(parts[0], parts[1]):
                    results.append(info)
                if len(results) >= 3:
                    break
        except Exception as error:
            log_func(f"  ⚠️ {self.name} 關鍵字搜尋失敗: {error}")
        return results

    def parse_entry(self, text):
        info = {"artist": "Unknown", "album": "Unknown", "year": "", "genre": "Unknown", "tracks": []}
        info['cover_urls'] = []
        info['cover_release_ids'] = []
        track_titles = {}
        for line in text.strip().split('\n'):
            line = line.strip()
            if line.lower().startswith('# cover:'):
                info['cover_urls'].append(line.split(':', 1)[1].strip())
            elif line.lower().startswith('# artid:'):
                info['cover_release_ids'].append(line.split(':', 1)[1].strip())
            if line.startswith("DTITLE="):
                full = line[7:]
                if " / " in full: info["artist"], info["album"] = full.split(" / ", 1)
                else: info["album"] = full
            elif line.startswith("DYEAR="): info["year"] = line[6:]
            elif line.startswith("DGENRE="): info["genre"] = line[7:]
            elif line.startswith("TTITLE"):
                try: k, v = line.split("=", 1); track_idx = int(k.replace("TTITLE", "")); track_titles[track_idx] = v
                except: pass
        for i in sorted(track_titles.keys()):
            info["tracks"].append({"num": str(i + 1), "title": track_titles[i], "artist": info["artist"]})
        return info

    def search_cover_art(self, artist, album, log_func):
        """GnuDB artsearch 擴充：回傳封面連結與 Cover Art Archive release IDs。"""
        result = {'cover_urls': [], 'cover_release_ids': []}
        if not (artist or album):
            return result
        params = self._params('artsearch')
        params.update(artist=artist, album=album)
        try:
            response = http_get(self.server_url, params=params, timeout=8)
            response.raise_for_status()
            lines = [line.strip() for line in response.text.splitlines() if line.strip()]
            if not lines or lines[0].split()[0] not in ('200', '210', '211'):
                return result
            for line in lines[1:]:
                if urllib.parse.urlparse(line).scheme in ('https', 'http'):
                    if len(result['cover_urls']) < 3:
                        result['cover_urls'].append(line)
                else:
                    try:
                        release_id = str(uuid.UUID(line))
                    except ValueError:
                        continue
                    if len(result['cover_release_ids']) < 3:
                        result['cover_release_ids'].append(release_id)
        except Exception as error:
            log_func(f'  ⚠️ GnuDB 封面補查失敗: {error}')
        return result

def build_local_disc_data(filepaths):
    """假設第一軌從 150 frame 開始，以載入順序及音長估算 CDDB 查詢參數。"""
    if not 1 <= len(filepaths) <= 99:
        raise ValueError("CDDB 需要 1 至 99 個音檔，請選擇同一張光碟的完整曲目。")
    offsets = []
    elapsed = Fraction(0)
    for filepath in filepaths:
        audio = MutagenFile(filepath)
        length = getattr(getattr(audio, 'info', None), 'length', None)
        if length is None or not math.isfinite(length) or length <= 0:
            raise ValueError(f"無法讀取有效音長: {os.path.basename(filepath)}")
        offsets.append(150 + round(elapsed * 75))
        elapsed += Fraction(str(length))
    leadout = 150 + round(elapsed * 75)
    if any(b <= a for a, b in zip(offsets, offsets[1:] + [leadout])):
        raise ValueError("音檔長度不足一個 CD frame，無法估算光碟結構。")
    seconds = leadout // 75
    duration = seconds - offsets[0] // 75
    if not 1 <= duration <= 65535:
        raise ValueError("總音長超出 CDDB 可比對的範圍。")
    checksum = sum(sum(int(digit) for digit in str(offset // 75)) for offset in offsets)
    discid = ((checksum % 255) << 24) | (duration << 8) | len(offsets)
    return {'discid': f'{discid:08x}', 'track_count': str(len(offsets)),
            'offsets': [str(offset) for offset in offsets], 'seconds': str(seconds)}


def caa_front(release):
    """MusicBrainz 版本在 Cover Art Archive 是否有正面封面：True／False；回應未提供時為 None。"""
    flag = (release.get('cover-art-archive') or {}).get('front')
    return None if flag is None else str(flag).lower() == 'true'


def cover_status(info, is_local=None):
    """版本清單顯示用的封面狀態：(代碼, 文字)。代碼為 yes／maybe／no。"""
    if is_local is None:  # 本機版本的曲目帶有來源檔案路徑
        is_local = any(t.get('source_path') for t in info.get('tracks', []))
    if info.get('_saved_edit'):
        if info.get('cover_action') == 'remove_front': return 'no', '移除正面'
        if info.get('cover_path'): return 'yes', '有（已設定）'
        return ('maybe', '保留原圖') if is_local else ('no', '無')
    if info.get('cover_path') or info.get('cover_url') or info.get('cover_urls') or info.get('cover_release_ids'):
        return 'yes', '有'
    front = info.get('_caa_front')
    if front is True:
        return 'yes', '有'
    if info.get('release_id') or info.get('release_group_id'):
        if front is None: return 'maybe', '未確認'
        # 這個版本沒有封面，但下載時會改用同專輯其他版本的封面
        return ('maybe', '可能（同專輯）') if info.get('release_group_id') else ('no', '無')
    source = info.get('source', '')
    if ('GnuDB' in source or 'FreeDB' in source) and (
            info.get('artist') not in ('', None, 'Unknown', 'Unknown Artist')
            or info.get('album') not in ('', None, 'Unknown', 'Unknown Album')):
        return 'maybe', '可能（補查）'
    return 'no', '無'


def cover_detail(info):
    """選取版本時的封面說明（來源與取得方式）。"""
    code, label = cover_status(info)
    if info.get('_saved_edit'):
        return {'有（已設定）': '使用你先前設定的封面', '移除正面': '寫入時移除正面封面',
                '保留原圖': '保留音檔原本的封面'}.get(label, '沒有設定封面')
    if info.get('cover_path'): return '已下載'
    if info.get('cover_url'): return '有（iTunes 專輯封面）'
    if info.get('cover_urls') or info.get('cover_release_ids'): return '有（GnuDB 提供的封面連結）'
    if info.get('_caa_front') is True: return '有（Cover Art Archive 正面封面）'
    if label == '可能（同專輯）': return '這個版本沒有封面，將改用同專輯其他版本的封面（若有）'
    if label == '未確認': return '資料來源未提供封面資訊，選定後會到 Cover Art Archive 查詢'
    if label == '可能（補查）': return '選定後會用專輯名稱到 GnuDB 補查封面'
    return '沒有封面' + ('；可在「封面」選單手動選擇或補查 iTunes' if code == 'no' else '')


def artist_credit_text(credits):
    return ''.join(credit if isinstance(credit, str) else
                   (credit.get('name') or credit.get('artist', {}).get('name', ''))
                   + credit.get('joinphrase', '') for credit in credits)


class MusicBrainzQueryEngine:
    @staticmethod
    def query(artist, album, log_func):
        if not (artist or album):
            return []
        fields = {}
        if artist: fields['artist'] = artist
        if album: fields['release'] = album
        candidates = []
        try:
            check_cancelled()
            search = MusicBrainzAPI.search_releases(limit=3, **fields)
            for match in search.get('release-list', [])[:3]:
                check_cancelled()
                try:
                    release = MusicBrainzAPI.get_release_by_id(
                            match['id'], includes=['artists', 'artist-credits', 'recordings', 'tags', 'release-groups', 'labels'])['release']
                    album_artist = artist_credit_text(release.get('artist-credit', [])) or artist or 'Unknown Artist'
                    media = release.get('medium-list', [])
                    tags = sorted(release.get('tag-list', []), key=lambda tag: int(tag.get('count', 0)), reverse=True)
                    for disc_index, medium in enumerate(media, 1):
                        tracks = []
                        for index, track in enumerate(medium.get('track-list', []), 1):
                            recording = track.get('recording', {})
                            track_artist = artist_credit_text(track.get('artist-credit') or recording.get('artist-credit', []))
                            tracks.append({'num': str(track.get('position', index)),
                                           'title': track.get('title') or recording.get('title', f'Track {index:02d}'),
                                           'artist': track_artist or album_artist,
                                           'duration': int(track.get('length') or recording.get('length') or 0) / 1000})
                        if not tracks:
                            continue
                        disc = str(medium.get('position', disc_index))
                        candidates.append({'source': f'MusicBrainz 關鍵字 (Disc {disc})',
                            'artist': album_artist, 'album': release.get('title', album or 'Unknown Album'),
                            'year': (release.get('date') or '')[:4],
                            'genre': tags[0]['name'] if tags else 'Unknown',
                            'disc': disc, 'total_discs': str(len(media)), 'tracks': tracks,
                            'cover_path': None, 'release_id': release['id'],
                            'country': release.get('country', ''),
                            'label': ', '.join(x.get('label', {}).get('name', '') for x in release.get('label-info-list', [])),
                            'catalog_number': ', '.join(x.get('catalog-number', '') for x in release.get('label-info-list', [])),
                            'release_group_id': release.get('release-group', {}).get('id'),
                            '_caa_front': caa_front(release)})
                except InterruptedError:
                    raise
                except Exception as error:
                    log_func(f"  ⚠️ MusicBrainz 版本讀取失敗: {error}")
        except InterruptedError:
            raise
        except Exception as error:
            log_func(f"  ⚠️ MusicBrainz 關鍵字搜尋失敗: {error}")
        return candidates


class NativeCDReader:
    """以 IOCTL_CDROM_READ_TOC_EX 讀取 CD-Text（Red Book 18 位元組 pack）。"""
    IOCTL_CDROM_READ_TOC_EX = 0x24054
    # 0x8F 尺寸資訊中的字元碼；台灣壓片常把 Big5 標成 ISO-8859-1，因此非 ASCII 時會再試其他編碼。
    CHARSETS = {0x00: 'iso-8859-1', 0x01: 'ascii', 0x80: 'cp932', 0x81: 'cp949', 0x82: 'gbk'}

    @classmethod
    def read_raw(cls, drive_letter):
        """回傳 CD-Text 原始資料（含 4 位元組表頭）；裝置錯誤時拋出 OSError。"""
        drive = drive_letter.replace('\\', '').replace('/', '').rstrip(':')[:1] + ':'
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
                                      ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
        kernel.CreateFileW.restype = ctypes.c_void_p
        kernel.DeviceIoControl.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32,
                                          ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]
        kernel.DeviceIoControl.restype = ctypes.c_int
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        # GENERIC_READ、FILE_SHARE_READ | FILE_SHARE_WRITE、OPEN_EXISTING
        handle = kernel.CreateFileW('\\\\.\\' + drive, 0x80000000, 3, None, 3, 0, None)
        if handle is None or handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            request = (ctypes.c_uint8 * 4)(5, 0, 0, 0)  # Format = CDROM_READ_TOC_EX_FORMAT_CDTEXT
            received = ctypes.c_uint32()

            def call(size):
                buffer = ctypes.create_string_buffer(size)
                if not kernel.DeviceIoControl(handle, cls.IOCTL_CDROM_READ_TOC_EX, request, ctypes.sizeof(request),
                                              buffer, size, ctypes.byref(received), None):
                    raise ctypes.WinError(ctypes.get_last_error())
                return buffer.raw[:received.value]

            # 先讀表頭取得實際長度，再配置足夠的緩衝區；舊版固定 4 KB 可能截斷多語系 CD-Text。
            try:
                header = call(4)
                size = int.from_bytes(header[:2], 'big') + 2 if len(header) >= 2 else 0xFFFE
            except OSError:
                size = 0xFFFE
            if size <= 4:
                return b''
            return call(min(max(size, 4), 0xFFFE))
        finally:
            kernel.CloseHandle(handle)

    @classmethod
    def _decode(cls, raw, charset, dbcs):
        if not raw:
            return ''
        if all(byte < 0x80 for byte in raw) and not dbcs:
            return raw.decode('ascii')
        declared = cls.CHARSETS.get(charset)
        if dbcs or charset in (0x80, 0x81, 0x82):
            order = [declared, 'cp932', 'big5', 'gbk', 'cp949', 'utf-8']
        else:
            order = ['utf-8', 'big5', 'cp932', 'gbk', 'iso-8859-1']
        for encoding in dict.fromkeys(e for e in order if e):
            try:
                return raw.decode(encoding)
            except UnicodeDecodeError:
                continue
        return raw.decode('iso-8859-1')

    @classmethod
    def _strings(cls, raw, charset, dbcs):
        """依 NUL 切出各欄位；保留空字串（空白曲名也佔一個位置），並處理 TAB「同上一首」。"""
        if not raw:
            return []
        separator = b'\x00\x00' if dbcs else b'\x00'
        values, previous = [], ''
        for part in raw.split(separator):
            text = cls._decode(part, charset, dbcs)
            if text in ('\t', '\t\t') and values:
                text = previous
            text = text.replace('\x00', '').strip()
            values.append(text)
            previous = text
        return values

    @classmethod
    def parse(cls, data, physical_count=0):
        """解析 CD-Text 原始資料，每個語系區塊回傳一筆候選資料。"""
        if len(data) < 4:
            return []
        valid = min(len(data), int.from_bytes(data[:2], 'big') + 2)
        blocks = {}
        for offset in range(4, valid - 17, 18):
            pack = data[offset:offset + 18]
            kind = pack[0]
            if not 0x80 <= kind <= 0x8F:
                continue
            number = (pack[3] >> 4) & 0x07
            block = blocks.setdefault(number, dict(dbcs=False, text={}, size=[]))
            if pack[3] & 0x80:
                block['dbcs'] = True
            if kind == 0x8F:
                block['size'].append((pack[1], pack[4:16]))
            else:
                block['text'].setdefault(kind, bytearray()).extend(pack[4:16])

        results = []
        for number, block in sorted(blocks.items()):
            size = b''.join(payload for _, payload in sorted(block['size']))
            charset = size[0] if size else (0x80 if block['dbcs'] else 0x00)
            first, last = (size[1], size[2]) if len(size) >= 3 and 1 <= size[1] <= size[2] <= 99 else (1, 0)
            dbcs = block['dbcs'] or charset in (0x80, 0x81, 0x82)
            text = block['text']
            titles = cls._strings(bytes(text.get(0x80, b'')), charset, dbcs)
            artists = cls._strings(bytes(text.get(0x81, b'')), charset, dbcs)
            if not any(titles) and not any(artists):
                continue
            genre_raw = bytes(text.get(0x87, b''))
            genres = cls._strings(genre_raw[2:], charset, dbcs) if len(genre_raw) > 2 else []
            # 曲數以實體 TOC 為準；其次採用 CD-Text 尺寸資訊；最後才用字串數量（結尾空白曲名不可截掉）。
            count = physical_count or (last - first + 1 if last else max(len(titles), len(artists)) - 1)
            if count <= 0:
                continue
            first = first if last else 1

            def field(values, index):
                return values[index] if index < len(values) else ''

            album_artist = field(artists, 0) or 'Unknown Artist'
            info = dict(artist=album_artist, album=field(titles, 0) or 'Unknown Album', year='',
                        genre=field(genres, 0) or 'Unknown', tracks=[], _block_num=number)
            for index in range(1, count + 1):
                track_no = first + index - 1
                track = dict(num=str(track_no), title=field(titles, index) or f'Track {track_no:02d}',
                             artist=field(artists, index) or album_artist)
                info['tracks'].append(track)
            results.append(info)
        return results

    @classmethod
    def get_cd_info(cls, drive_letter, physical_count=0):
        """讀取並解析 CD-Text；光碟沒有 CD-Text 回傳 []，裝置錯誤時拋出 OSError。"""
        return cls.parse(cls.read_raw(drive_letter), physical_count)

class iTunesQueryEngine:
    """ iTunes API 查詢引擎 (透過關鍵字搜尋) """
    @staticmethod
    def query(artist, album, physical_count, log_func):
        results = []
        try:
            term = f"{artist} {album}".strip()
            log_func(f"  📡 連線 iTunes (搜尋關鍵字: {term})...")
            # limit=3 避免抓取過多不相關的專輯
            search_url = f"https://itunes.apple.com/search?term={urllib.parse.quote(term)}&entity=album&limit=3"
            resp = http_get(search_url, timeout=8)
            resp.raise_for_status()
            data = resp.json()
            
            for album_data in data.get("results", []):
                check_cancelled()
                # 容許軌道數量有些微誤差 (iTunes 有時會包含數位小冊子、影片或額外 Bonus 軌)
                if physical_count > 0 and abs(album_data.get("trackCount", 0) - physical_count) > 3:
                    continue
                    
                collection_id = album_data["collectionId"]
                lookup_url = f"https://itunes.apple.com/lookup?id={collection_id}&entity=song"
                lookup_resp = http_get(lookup_url, timeout=8)
                lookup_resp.raise_for_status()
                lookup_data = lookup_resp.json()
                
                songs = [item for item in lookup_data.get("results", []) if item.get("wrapperType") == "track"]
                if not songs: continue
                
                cover_url = album_data.get("artworkUrl100", "").replace("100x100bb.jpg", "600x600bb.jpg")
                
                info = {
                    "artist": album_data.get("artistName", "Unknown Artist"),
                    "album": album_data.get("collectionName", "Unknown Album"),
                    "year": (album_data.get("releaseDate") or "")[:4],
                    "genre": album_data.get("primaryGenreName", "Unknown"),
                    "cover_url": cover_url,
                    "tracks": []
                }
                
                songs.sort(key=lambda x: (x.get("discNumber", 1), x.get("trackNumber", 1)))
                discs = {}
                for song in songs:
                    disc = int(song.get('discNumber', 1))
                    discs.setdefault(disc, []).append(song)
                total_discs = max(int(album_data.get('discCount', 1)), max(discs))
                for disc, disc_songs in sorted(discs.items()):
                    disc_info = dict(info, disc=str(disc), total_discs=str(total_discs), tracks=[])
                    for song in disc_songs:
                        disc_info['tracks'].append({
                            'num': str(song.get('trackNumber', len(disc_info['tracks']) + 1)),
                            'title': song.get('trackName', 'Unknown'),
                            'artist': song.get('artistName', info['artist']),
                            'duration': float(song.get('trackTimeMillis') or 0) / 1000})
                    results.append(disc_info)
        except Exception as e: log_func(f"  ⚠️ iTunes 錯誤: {e}")
        return results

class MetadataManager:
    def __init__(self, logger_func):
        self.log = logger_func
        self.disc_reader = DiscIDWrapper()
        self.cancel_event = threading.Event()
        self.enabled_sources = {'MusicBrainz', 'GnuDB', 'iTunes'}
        self._search_cache = {}
        
        self.cddb_sources = [
            CDDBQueryEngine("https://gnudb.gnudb.org/~cddb/cddb.cgi", "GnuDB"),
            CDDBQueryEngine("http://freedb.dbpoweramp.com/~cddb/cddb.cgi", "FreeDB (dbPowerAmp)"),
            CDDBQueryEngine("http://tracktype.org/~cddb/cddb.cgi", "FreeDB (TrackType)")
        ]

    def check_dependency(self): return self.disc_reader.lib is not None

    def request_stop(self):
        self.cancel_event.set()

    def _source_allowed(self, name):
        enabled = getattr(self, '_active_sources', None)
        return enabled is None or ('legacy' if name.startswith('FreeDB') else name) in enabled

    def fetch_local_candidates(self, filepaths, artist='', album='', sources=None):
        event = getattr(self, 'cancel_event', None)
        if event is None: event = threading.Event()
        self._active_sources = sources if sources is not None else getattr(self, 'enabled_sources', None)
        key = None
        if hasattr(self, '_search_cache'):
            signature = tuple((str(Path(p).resolve()), Path(p).stat().st_size, Path(p).stat().st_mtime_ns) for p in filepaths)
            key = ('local', signature, artist, album, tuple(sorted(self._active_sources or [])))
        with query_context(event):
            if key in getattr(self, '_search_cache', {}) and time.monotonic() - self._search_cache[key][0] < 900:
                self.log('已使用本次程式的查詢快取（15 分鐘）')
                return copy.deepcopy(self._search_cache[key][1])
            result = self._fetch_local_candidates(filepaths, artist, album)
            check_cancelled()
            if key is not None: self._search_cache[key] = (time.monotonic(), copy.deepcopy(result))
            return result

    def _fetch_local_candidates(self, filepaths, artist='', album=''):
        """保留各來源的封面線索，於使用者選擇版本後再下載。"""
        if not filepaths:
            return []
        candidates = []
        seen = set()

        def append_results(results, source):
            for info in results:
                if not info or not info.get('tracks'):
                    continue
                info = copy.deepcopy(info)
                identity = (source.split(' (')[0], info.get('artist'), info.get('album'),
                            info.get('disc', '1'), info.get('release_id'), tuple((t.get('num'), t.get('title'), t.get('artist'))
                                                       for t in info['tracks']))
                if identity in seen:
                    continue
                seen.add(identity)
                info.setdefault('year', '')
                info.setdefault('genre', 'Unknown')
                info.setdefault('disc', '1')
                info.setdefault('total_discs', '1')
                info['source'] = source
                info.setdefault('cover_path', None)
                candidates.append(info)

        try:
            disc_data = build_local_disc_data(filepaths)
            self.log('📀 依音長估算光碟結構；請使用同一張 CD 的完整曲目與原始順序，結果需人工核對。')
        except Exception as error:
            disc_data = None
            self.log(f'⚠️ 略過 CDDB 音長比對: {error}')
        for source in self.cddb_sources:
            check_cancelled()
            if not self._source_allowed(source.name): continue
            if disc_data:
                self.log(f'📡 查詢 {source.name}（音長估算）...')
                try:
                    append_results(source.query(disc_data, self.log), f'{source.name} (音長估算)')
                except Exception as error:
                    self.log(f'  ⚠️ {source.name} 查詢失敗: {error}')
            if source.name == 'GnuDB' and (artist or album):
                self.log('📡 搜尋 GnuDB（演出者／專輯關鍵字）...')
                try:
                    append_results(source.search(artist, album, self.log, track_count=len(filepaths)), 'GnuDB (關鍵字)')
                except Exception as error:
                    self.log(f'  ⚠️ GnuDB 關鍵字搜尋失敗: {error}')
        if artist or album:
            self.log('📡 搜尋 MusicBrainz（演出者／專輯關鍵字）...')
            if self._source_allowed('MusicBrainz'):
                for info in MusicBrainzQueryEngine.query(artist, album, self.log):
                    append_results([info], info['source'])
            self.log('📡 搜尋 iTunes（演出者／專輯關鍵字）...')
            try:
                for info in (iTunesQueryEngine.query(artist, album, 0, self.log) if self._source_allowed('iTunes') else []):
                    append_results([info], f"iTunes 關鍵字 (Disc {info.get('disc', '1')})")
            except Exception as error:
                self.log(f'  ⚠️ iTunes 查詢失敗: {error}')
        self.log(f'✅ 本機多來源搜尋完成，共找到 {len(candidates)} 筆資料。')
        return candidates
    
    def get_cd_drives(self):
        return get_cd_drives()

    def close(self):
        reader = getattr(self, 'disc_reader', None)
        if isinstance(reader, DiscIDWrapper): reader.close()
        directory = getattr(self, '_cover_directory', None)
        if directory is not None:
            directory.cleanup()
            self._cover_directory = None

    def _cover_cache(self):
        import tempfile
        if getattr(self, '_cover_directory', None) is None:
            self._cover_directory = tempfile.TemporaryDirectory(prefix='covers-', dir=get_base_path())
        return self._cover_directory.name

    def _ensure_tracks(self, info, physical_count):
        if not info: return None
        if "artist" not in info: info["artist"] = "Unknown Artist"
        if "album" not in info: info["album"] = "Unknown Album"
        if "genre" not in info: info["genre"] = "Unknown"
        if "year" not in info: info["year"] = ""
        
        if "disc" not in info: info["disc"] = "1"
        if "total_discs" not in info: info["total_discs"] = "1"
        
        if "tracks" not in info: info["tracks"] = []
        if info['tracks']: return info
        
        info['tracks'] = [dict(num=str(i), title=f'Track {i:02d}', artist=info['artist'])
                          for i in range(1, physical_count + 1)]
        return info

    def download_cover(self, release_id, release_group_id=None):
        """取得選定 MusicBrainz 版本正面封面，再嘗試同專輯群組的正面封面。"""
        for kind, identifier in (('release', release_id), ('release-group', release_group_id)):
            if not identifier:
                continue
            try:
                identifier = str(uuid.UUID(identifier))
                response = http_get(f'https://coverartarchive.org/{kind}/{identifier}/', timeout=10)
                if response.status_code == 404:
                    continue
                response.raise_for_status()
                for picture in response.json().get('images', []):
                    if not (picture.get('front') or 'Front' in picture.get('types', [])):
                        continue
                    thumbnails = picture.get('thumbnails', {})
                    urls = [thumbnails.get('1200'), thumbnails.get('large'),
                            thumbnails.get('500'), picture.get('image')]
                    for url in dict.fromkeys(url for url in urls if url):
                        path = self._download_image(url)
                        if path:
                            label = 'MusicBrainz 版本' if kind == 'release' else 'MusicBrainz 同專輯群組'
                            self.log(f'  🖼️ 已取得 {label} 的正面封面。')
                            self.cover_origin = label + '｜' + url
                            return path
            except Exception as error:
                self.log(f'  ⚠️ MusicBrainz 封面取得失敗: {error}')
        return None

    def _fetch_cover_bytes(self, candidates):
        """依序嘗試網址，回傳 (內容, 實際網址)；單張上限 20 MiB。"""
        error = None
        for url in candidates:
            try:
                response = http_get(url, timeout=15, stream=True)
                try:
                    response.raise_for_status()
                    if int(response.headers.get('Content-Length') or 0) > 20 * 1024 * 1024:
                        raise ValueError('封面超過 20 MiB 上限')
                    chunks, size = [], 0
                    for chunk in response.iter_content(65536):
                        check_cancelled()
                        size += len(chunk)
                        if size > 20 * 1024 * 1024: raise ValueError('封面超過 20 MiB 上限')
                        chunks.append(chunk)
                    return b''.join(chunks), url
                finally:
                    response.close()
            except InterruptedError:
                raise
            except ValueError:
                raise
            except Exception as exc:
                error = exc
        raise error or ValueError('沒有可用的封面網址')

    def _download_image(self, url):
        """驗證圖片內容，依真實 JPEG／PNG 格式儲存獨立的暫存封面。"""
        if not isinstance(url, str) or urllib.parse.urlparse(url).scheme not in ('http', 'https'):
            return None
        if url.startswith('http://'):
            # 先嘗試 HTTPS，避免封面在傳輸中被竄改；主機不支援時才退回原本的 HTTP 網址。
            candidates = ['https://' + url[len('http://'):], url]
            if url.startswith('http://coverartarchive.org/'): candidates = candidates[:1]
        else:
            candidates = [url]
        try:
            key = hashlib.sha256(candidates[0].encode('utf-8')).hexdigest()[:24]
            for extension in ('.jpg', '.png'):
                cached = os.path.join(self._cover_cache(), f'temp_cover_{key}{extension}')
                if os.path.isfile(cached):
                    with Image.open(cached, formats=COVER_FORMATS) as picture:
                        picture.verify()
                    self.cover_origin = candidates[0]
                    return cached
            data, url = self._fetch_cover_bytes(candidates)
            # 只讓 Pillow 解析 JPEG／PNG，其他格式（PSD、EPS、PDF、TIFF…）的解碼器不會被觸發。
            with Image.open(BytesIO(data), formats=COVER_FORMATS) as picture:
                if picture.width * picture.height > 30000000:
                    raise ValueError('封面超過 3,000 萬像素上限')
                image_format = picture.format
                picture.verify()
            if image_format not in ('JPEG', 'PNG'):
                raise ValueError(f'不支援的封面格式: {image_format}')
            extension = '.png' if image_format == 'PNG' else '.jpg'
            path = os.path.join(self._cover_cache(), f'temp_cover_{key}{extension}')
            with open(path, 'wb') as cover:
                cover.write(data)
            self.cover_origin = url
            return path
        except Exception as error:
            if isinstance(error, InterruptedError): raise
            self.log(f'  ⚠️ 封面下載失敗，保留原有封面: {error}')
        return None

    def resolve_cover(self, info):
        """只解析選定版本的封面；沒有可用圖片時回傳 None。"""
        existing = info.get('cover_path')
        if existing and os.path.isfile(existing):
            return existing
        if info.get('release_id') or info.get('release_group_id'):
            path = self.download_cover(info.get('release_id'), info.get('release_group_id'))
            if path:
                return path
        urls = ([info['cover_url']] if info.get('cover_url') else []) + info.get('cover_urls', [])
        for url in dict.fromkeys(urls):
            if path := self._download_image(url):
                return path
        for release_id in dict.fromkeys(info.get('cover_release_ids', [])):
            if path := self.download_cover(release_id):
                return path
        source = info.get('source', '')
        if 'GnuDB' in source or 'FreeDB' in source:
            # 傳統 FreeDB 沒有標準封面欄位，使用專輯名稱向 GnuDB 補查封面。
            artist, album = info.get('artist', ''), info.get('album', '')
            if artist in ('Unknown', 'Unknown Artist'): artist = ''
            if album in ('Unknown', 'Unknown Album'): album = ''
            if artist or album:
                gnudb = next((entry for entry in self.cddb_sources if entry.name == 'GnuDB'), None)
                if gnudb:
                    self.log('  🖼️ 透過 GnuDB artsearch 補查此專輯的封面...')
                    found = gnudb.search_cover_art(artist, album, self.log)
                    for url in found.get('cover_urls', [])[:3]:
                        if path := self._download_image(url):
                            return path
                    for release_id in found.get('cover_release_ids', [])[:3]:
                        if path := self.download_cover(release_id):
                            return path
        return None

    def fetch_all_candidates(self, drive_letter, use_native_first=False, sources=None):
        event = getattr(self, 'cancel_event', None)
        if event is None: event = threading.Event()
        self._active_sources = sources if sources is not None else getattr(self, 'enabled_sources', None)
        with query_context(event):
            result = self._fetch_all_candidates(drive_letter, use_native_first)
            check_cancelled()
            return result

    def _read_cd_text(self, drive_letter, physical_count, attempts=3):
        """CD-Text 每次都直接讀光碟（不放入快取）；光碟剛插入尚未就緒時短暫重試。"""
        self.log("💿 正在讀取 CD-Text...")
        error, results = None, None
        for attempt in range(attempts):
            check_cancelled()
            try:
                results = NativeCDReader.get_cd_info(drive_letter, physical_count)
                break
            except OSError as exc:
                error = exc
                if attempt + 1 < attempts: cancellable_wait(0.8)
        if not results:
            reason = f'：{error}' if error else ''
            self.log(f"  ℹ️ 未讀到 CD-Text（此光碟可能沒有 CD-Text，或光碟機不支援讀取）{reason}")
            return []
        candidates = []
        for info in results:
            info = self._ensure_tracks(info, physical_count)
            block = info.pop("_block_num", 0)
            info["source"] = f"CD-Text (Block {block})"
            info["cover_path"] = None
            candidates.append(info)
            self.log(f"  ✅ CD-Text：{info['artist']}／{info['album']}（{len(info['tracks'])} 首）")
        return candidates

    def _fetch_all_candidates(self, drive_letter, use_native_first=False):
        if not self.disc_reader.read_drive(drive_letter):
            raise RuntimeError('無法讀取光碟目錄，請確認已放入音樂 CD 並等候辨識完成')

        physical_count = self.disc_reader.get_track_count()
        if physical_count <= 0: raise RuntimeError('光碟未回報有效曲數')
        signature = self.disc_reader.get_mb_discid()

        # 1. CD-Text（本機資料，不經網路也不放入快取，避免一次讀取失敗後 15 分鐘內都看不到）
        cdtext = self._read_cd_text(drive_letter, physical_count) if use_native_first else []

        cache_key = ('cd', signature, bool(use_native_first), tuple(sorted(getattr(self, '_active_sources', None) or [])))
        cached = getattr(self, '_search_cache', {}).get(cache_key) if isinstance(signature, str) and signature else None
        if cached and time.monotonic() - cached[0] < 900:
            self.log('已使用本次程式的光碟查詢快取（15 分鐘）')
            network = copy.deepcopy(cached[1])
        else:
            network, complete = self._fetch_disc_network(signature, self.disc_reader.get_freedb_data(), physical_count, cdtext)
            # 有來源逾時或連線失敗時不快取，下次搜尋才會重新查詢。
            if complete and isinstance(signature, str) and signature and hasattr(self, '_search_cache'):
                self._search_cache[cache_key] = (time.monotonic(), copy.deepcopy(network))

        check_cancelled()
        candidates = cdtext + network
        for item in candidates:
            item['_disc_signature'] = signature
            item['_track_delta'] = len(item.get('tracks', [])) - physical_count
            item['_match_basis'] = 'CD Disc ID／TOC' if item.get('release_id') or 'GnuDB' in item.get('source', '') else 'CD-Text／關鍵字'
        self.log(f"✅ 搜尋完成，共找到 {len(candidates)} 筆資料")
        return candidates, physical_count

    def _fetch_disc_network(self, mb_id, disc_data, physical_count, cdtext):
        """查詢線上來源；回傳 (候選資料, 是否所有來源都正常完成)。"""
        candidates = []
        failed = []

        def log(message):
            # 各查詢引擎以「⚠️」回報連線／伺服器錯誤，用來判斷結果是否完整。
            if '⚠️' in str(message): failed.append(message)
            self.log(message)

        # 2. MusicBrainz（走訪每個 Release 的所有 Disc）
        if self._source_allowed('MusicBrainz') and mb_id:
            self.log("🔍 正在搜尋 MusicBrainz（Disc ID）...")
            try:
                check_cancelled()
                res = MusicBrainzAPI.get_releases_by_discid(mb_id, includes=["artists", "recordings", "release-groups", "labels"])
                releases = res.get("disc", {}).get("release-list", [])
                if not releases:
                    self.log("  ℹ️ MusicBrainz 查無此光碟")
                for rel in releases[:3]:
                    album_artist = artist_credit_text(rel.get("artist-credit", [])) or "Unknown Artist"
                    total_discs = str(rel.get("medium-count", "1"))
                    for medium in rel.get("medium-list", []):
                        disc_pos = str(medium.get("position", "1"))
                        info = {
                            "source": f"MB: {rel.get('title')} (Disc {disc_pos})",
                            "artist": album_artist,
                            "album": rel.get("title", "Unknown"),
                            "year": (rel.get("date") or "").split("-")[0],
                            "genre": "Unknown",
                            "disc": disc_pos,
                            "total_discs": total_discs,
                            "tracks": [],
                            "cover_path": None,
                            "release_id": rel["id"],
                            "release_group_id": rel.get('release-group', {}).get('id'),
                            "_caa_front": caa_front(rel),
                            "country": rel.get('country', ''),
                            "label": ', '.join(x.get('label', {}).get('name', '') for x in rel.get('label-info-list', [])),
                            "catalog_number": ', '.join(x.get('catalog-number', '') for x in rel.get('label-info-list', [])),
                        }
                        for t in medium.get("track-list", []):
                            recording = t.get("recording", {})
                            track_artist = artist_credit_text(t.get("artist-credit") or recording.get("artist-credit", []))
                            info["tracks"].append({"num": t.get("number") or str(t.get("position", len(info["tracks"]) + 1)),
                                                   "title": t.get("title") or recording.get("title", ""),
                                                   "artist": track_artist or album_artist,
                                                   'duration': int(t.get('length') or recording.get('length') or 0) / 1000})
                        # 軌數不符的 Disc 也列出，由使用者依「軌數差」選擇吻合的一張。
                        candidates.append(info)
            except InterruptedError:
                raise
            except Exception as e:
                log(f"  ⚠️ MusicBrainz 錯誤: {e}")

        # 3. CDDB
        if disc_data:
            self.log("🔍 搜尋線上 CDDB 伺服器...")
            for source in self.cddb_sources:
                check_cancelled()
                if not self._source_allowed(source.name): continue
                self.log(f"  📡 連線 {source.name}...")
                results = source.query(disc_data, log)
                for idx, info in enumerate(results):
                    if info.get("artist") == "Unknown" and info.get("album") == "Unknown": continue
                    info = self._ensure_tracks(info, physical_count)
                    info["source"] = f"{source.name} (#{idx+1})"
                    info["cover_path"] = None
                    info["disc"] = "1"
                    info["total_discs"] = "1"
                    candidates.append(info)

        # 4. iTunes（以 CD-Text 與前面找到的演出者／專輯再搜尋）
        search_terms = []
        for c in cdtext + candidates:
            art = c.get("artist", "").strip()
            alb = c.get("album", "").strip()
            if art and alb and "Unknown" not in art and "Unknown" not in alb:
                if (art, alb) not in search_terms:
                    search_terms.append((art, alb))

        if search_terms and self._source_allowed('iTunes'):
            self.log("🔍 嘗試以現有資訊進一步搜尋 iTunes 獲取高品質資料...")
            for art, alb in search_terms:
                check_cancelled()
                itunes_results = iTunesQueryEngine.query(art, alb, physical_count, log)
                for idx, res in enumerate(itunes_results):
                    res.setdefault('cover_path', None)
                    res = self._ensure_tracks(res, physical_count)
                    res["source"] = f"iTunes (#{idx+1})"
                    candidates.append(res)
                if itunes_results: break  # 找到一組就停止，避免介面彈出太多重複的
        return candidates, not failed
