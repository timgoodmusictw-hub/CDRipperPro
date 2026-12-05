"""健康檢測選項與離線校驗原型；不查詢、提交或修復線上資料庫。"""
from array import array
import hashlib
from pathlib import Path
import re
import struct
import sys
import wave
import xml.etree.ElementTree as ET
import zlib

from verification import validate_toc, track_frames
from cd_offset import validate_read_speed

DEFAULT_HEALTH = dict(report=True, double_read=True, reread=False, hardware_probe=False,
                      accuraterip=False, ctdb=False, offset_samples=None,
                      accuraterip_reference='', ctdb_reference='', read_speed=0)

HEALTH_STATUS = dict(read_instability_detected='發現讀取不穩定，未判定物理損傷',
                     incomplete='檢測未完整完成', not_examined='未檢測',
                     repeatable_only='雙次一致，僅代表重現性', single_read_only='單次完成，未校驗重現性',
                     advanced_check_inconclusive='進階比對不符或未完成，請查看報告')


def health_options(options=None):
    values = dict(DEFAULT_HEALTH)
    if options is not None:
        if not isinstance(options, dict) or set(options)-set(values): raise ValueError('不支援的健康檢測設定')
        values.update(options)
    for key in ('report', 'double_read', 'reread', 'hardware_probe', 'accuraterip', 'ctdb'):
        if type(values[key]) is not bool: raise ValueError('檢測選項必須為開關')
    offset = values['offset_samples']
    validate_read_speed(values['read_speed'])
    if offset is not None and (type(offset) is not int or not -2940 <= offset <= 2940):
        raise ValueError('實驗偏移須為 -2940～2940 個立體聲取樣，空白代表未知')
    if values['reread'] and not values['double_read']: raise ValueError('額外重讀必須搭配雙次讀取')
    for key in ('accuraterip_reference', 'ctdb_reference'):
        if not isinstance(values[key], str) or len(values[key]) > 4096: raise ValueError('離線參考檔路徑不正確')
    for key in ('accuraterip', 'ctdb'):
        if values[key] and not values[key+'_reference']: raise ValueError('請選擇 '+key+' 離線參考檔')
    return values


def reference_bytes(path):
    with Path(path).open('rb') as stream:
        data = stream.read(1024*1024+1)
    if not data or len(data) > 1024*1024: raise ValueError('離線參考檔必須介於 1 byte 與 1 MiB')
    return data


def disc_ids(toc):
    validate_toc(toc)
    if toc['first_track'] != 1 or toc['offsets'][0] != 150:
        raise ValueError('離線原型目前只支援從標準 150 扇區起點開始的完整音樂 CD')
    starts = [n-150 for n in toc['offsets']]
    leadout = toc['leadout']-150
    digit_sum = sum(sum(map(int, str(n//75))) for n in toc['offsets'])
    cddb = ((digit_sum % 255) << 24) | ((toc['leadout']//75-toc['offsets'][0]//75) << 8) | len(starts)
    return (sum(starts)+leadout) & 0xffffffff, sum(max(n, 1)*(i+1) for i, n in enumerate(starts+[leadout])) & 0xffffffff, cddb


def parse_dbar(data, toc):
    ids = disc_ids(toc)
    count = len(toc['offsets'])
    records, pos = [], 0
    while pos < len(data):
        if len(data)-pos < 13: raise ValueError('AccurateRip 參考檔表頭不完整')
        tracks, first, second, cddb = struct.unpack_from('<BIII', data, pos)
        size = 13+tracks*9
        if not 1 <= tracks <= 99 or pos+size > len(data): raise ValueError('AccurateRip 參考檔曲目資料不完整')
        if tracks == count and (first, second, cddb) == ids:
            records.append([dict(confidence=c, crc=crc) for c, crc, _ in
                            struct.iter_unpack('<BII', data[pos+13:pos+size])])
        pos += size
    if not records: raise ValueError('AccurateRip 離線參考檔與目前光碟 TOC 不符')
    return records


def parse_ctdb(data, toc):
    disc_ids(toc)
    # 不接受 DTD／實體；只讀取官方 XML 的 entry、toc、crc32、confidence 欄位。
    text = data.decode('utf-8-sig')
    if '\x00' in text or '<!DOCTYPE' in text.upper() or '<!ENTITY' in text.upper(): raise ValueError('CTDB XML 僅支援無 DTD／實體的 UTF-8')
    expected = ':'.join(str(n-150) for n in toc['offsets']+[toc['leadout']])
    records = []
    try:
        root = ET.fromstring(text)
        for row in root.iter():
            if row.tag.split('}')[-1] != 'entry' or row.get('toc') != expected: continue
            value = row.get('crc32', '')
            confidence = int(row.get('confidence', '0'))
            stride = int(row.get('stride', '0'))
            if not re.fullmatch(r'[a-fA-F0-9]{8}', value) or not 0 <= confidence <= 2**31-1 or not 588 <= stride <= 58800:
                raise ValueError('CTDB 參考欄位不正確或 stride 不受支援')
            records.append(dict(crc=int(value, 16), confidence=confidence, stride=stride))
    except ET.ParseError as exc: raise ValueError('CTDB XML 格式不正確') from exc
    if not records: raise ValueError('CTDB 離線參考檔與目前光碟 TOC 不符')
    if len({row['stride'] for row in records}) > 8: raise ValueError('CTDB 參考檔 stride 種類過多')
    return records


def pcm_range(paths, start, end, cancelled=lambda: False):
    """跨曲目讀指定立體聲取樣區間，不補零、不改寫來源 WAV。"""
    position = 0
    for path in paths:
        with wave.open(str(path), 'rb') as audio:
            if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate(), audio.getcomptype()) != (2, 2, 44100, 'NONE'):
                raise ValueError('離線校驗需要 CD 規格 PCM')
            length = audio.getnframes()
            lo, hi = max(0, start-position), min(length, end-position)
            if lo < hi:
                audio.setpos(lo)
                remaining = hi-lo
                while remaining:
                    if cancelled(): raise InterruptedError('已取消離線校驗')
                    block = audio.readframes(min(65536, remaining))
                    if not block or len(block) % 4: raise ValueError('離線校驗 PCM 不完整')
                    remaining -= len(block)//4
                    yield block
            position += length
    if start < 0 or end > position: raise ValueError('偏移需要的相鄰音訊不完整，不補零宣稱通過')


def ar_checksums(paths, toc, offset=0, cancelled=lambda: False):
    result, position = [], 0
    for number in range(1, toc['last_track']+1):
        length = track_frames(toc, number)
        first = 2940-1 if number == 1 else 0
        last = length-2940 if number == toc['last_track'] else length
        if last <= first: raise ValueError('曲目過短，不適用離線 AccurateRip 原型')
        v1 = v2 = 0
        index = first+1
        for block in pcm_range(paths, position+first+offset, position+last+offset, cancelled):
            words = array('I'); words.frombytes(block)
            if sys.byteorder != 'little': words.byteswap()
            for value in words:
                product = value*index
                v1 = (v1+product) & 0xffffffff
                v2 = (v2+(product & 0xffffffff)+(product >> 32)) & 0xffffffff
                index += 1
        result.append(dict(track=number, v1=f'{v1:08x}', v2=f'{v2:08x}'))
        position += length
    return result


def ctdb_checksum(paths, toc, offset=0, cancelled=lambda: False, stride=5880):
    total = sum(track_frames(toc, n) for n in range(1, toc['last_track']+1))
    suffix = stride+total % stride
    if total <= stride+suffix: raise ValueError('音訊過短，不適用 CTDB 原型')
    crc = 0
    for block in pcm_range(paths, stride+offset, total-suffix+offset, cancelled): crc = zlib.crc32(block, crc)
    return f'{crc:08x}'


def offline_checks(paths, toc, options, references, cancelled=lambda: False):
    result = dict(offset=dict(status='unknown' if options['offset_samples'] is None else 'manual_unvalidated',
                              samples=options['offset_samples'], scope='offline_checksums_only', calibrated=False))
    offset = options['offset_samples'] or 0
    for kind in ('accuraterip', 'ctdb'):
        if not options[kind]: continue
        data, records = references[kind]
        report = dict(status='offline_candidate_only', experimental=True, reference_sha256=hashlib.sha256(data).hexdigest(),
                      online_verified=False, offset_samples=options['offset_samples'])
        if kind == 'accuraterip':
            report['tracks'] = ar_checksums(paths, toc, offset, cancelled)
            for index, row in enumerate(report['tracks']):
                row['reference_confidence'] = sum(record[index]['confidence'] for record in records
                    if record[index]['crc'] in (int(row['v1'], 16), int(row['v2'], 16)))
                row['candidate_match'] = row['reference_confidence'] > 0
            report['candidate_match'] = all(row['candidate_match'] for row in report['tracks'])
        else:
            report['crc32_by_stride'] = {str(stride): ctdb_checksum(paths, toc, offset, cancelled, stride)
                                        for stride in sorted({row['stride'] for row in records})}
            report['reference_confidence'] = sum(row['confidence'] for row in records
                if row['crc'] == int(report['crc32_by_stride'][str(row['stride'])], 16))
            report['candidate_match'] = report['reference_confidence'] > 0
        if options['offset_samples'] is None: report['status'] = 'offset_unknown'
        else: report['status'] = 'offline_reference_match' if report['candidate_match'] else 'offline_reference_mismatch'
        result[kind] = report
    return result
