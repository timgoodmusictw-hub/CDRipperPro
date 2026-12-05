"""CD 原始 PCM 指紋與小型報告；不把重複讀取一致視為資料庫驗證。"""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import tempfile
import uuid
import wave

from config import UA_VER
from fileops import publish
from utils import resource_path
from cd_offset import validate_read_offset, validate_read_speed, read_speed_label

DEFAULT_VERIFICATION = dict(report=False, double_read=False, lossless_compare=False, read_offset_samples=0, read_speed=0)
VERIFICATION_SETTINGS_REVISION = 2


def verification_options(options=None):
    values = dict(DEFAULT_VERIFICATION)
    if options is not None:
        if not isinstance(options, dict) or set(options)-set(values):
            raise ValueError('不支援的 CD 校驗設定')
        values.update(options)
    if any(type(values[key]) is not bool for key in ('report', 'double_read', 'lossless_compare')):
        raise ValueError('CD 校驗選項必須為開關')
    validate_read_offset(values['read_offset_samples'])
    validate_read_speed(values['read_speed'])
    return values


def verification_preferences(preferences):
    """升級一次將擷取選用校驗預設關閉；保留偏移及之後的手動選擇。"""
    try:
        values = verification_options(preferences.get('cd_verification'))
    except ValueError:
        values = verification_options()
    if preferences.get('cd_verification_revision') != VERIFICATION_SETTINGS_REVISION:
        values.update(report=False, double_read=False, lossless_compare=False)
    return values


def cd_track_status(row):
    if row['status'] != 'success':
        return {'failed': '失敗', 'cancelled': '取消', 'skipped': '略過'}.get(row['status'], row['status'])
    return '雙次一致' if row.get('verification', {}).get('double_read') == 'match' else '未校驗'


def validate_toc(toc):
    if not isinstance(toc, dict): raise ValueError('缺少實體 CD TOC')
    first, last = toc.get('first_track'), toc.get('last_track')
    offsets, leadout = toc.get('offsets'), toc.get('leadout')
    if (type(first) is not int or type(last) is not int or not 1 <= first <= last <= 99
            or not isinstance(offsets, list) or len(offsets) != last-first+1
            or any(type(value) is not int or value < 0 for value in offsets)
            or type(leadout) is not int or leadout <= 0):
        raise ValueError('實體 CD TOC 格式不完整')
    if any(b <= a for a, b in zip(offsets, offsets[1:]+[leadout])):
        raise ValueError('實體 CD TOC 軌界不正確')
    return toc


def track_frames(toc, number):
    validate_toc(toc)
    if type(number) is not int or not toc['first_track'] <= number <= toc['last_track']:
        raise ValueError('所選曲號不在目前光碟 TOC 中')
    index = number-toc['first_track']
    ends = toc['offsets'][1:]+[toc['leadout']]
    return (ends[index]-toc['offsets'][index])*588


def wave_fingerprint(path, cancelled=lambda: False):
    value = hashlib.sha256()
    total = 0
    with wave.open(str(path), 'rb') as source:
        if (source.getnchannels(), source.getsampwidth(), source.getframerate(), source.getcomptype()) != (2, 2, 44100, 'NONE'):
            raise ValueError('CD 原始校驗需要 44.1 kHz／16 bit／雙聲道 PCM')
        frames = source.getnframes()
        while True:
            if cancelled(): raise InterruptedError('已取消 PCM 校驗')
            block = source.readframes(65536)
            if not block: break
            value.update(block)
            total += len(block)
    if not frames or total != frames*4:
        raise ValueError('擷取 WAV 的 PCM 不完整')
    return dict(format='s16le', sample_rate=44100, channels=2, frames=frames, bytes=total,
                sha256=value.hexdigest())


def first_pcm_difference(left, right, cancelled=lambda: False):
    position = 0
    with wave.open(str(left), 'rb') as a, wave.open(str(right), 'rb') as b:
        while True:
            if cancelled(): raise InterruptedError('已取消差異位置檢查')
            x, y = a.readframes(65536), b.readframes(65536)
            if x != y:
                index = next((i for i, pair in enumerate(zip(x, y)) if pair[0] != pair[1]), min(len(x), len(y)))
                frame = position+index//4
                return dict(source='pcm_comparison_only', sample_frame=frame, track_seconds=round(frame/44100, 6))
            if not x: return None
            position += len(x)//4


def new_report(drive, toc, options, mode):
    tools = {}
    for name in ('tool-manifest.json', 'build_config/tool-manifest.json'):
        try:
            manifest = json.loads(Path(resource_path(name)).read_text(encoding='utf-8'))
            tools = dict(freac=manifest['freac_version'], ffmpeg=manifest['ffmpeg_version'], source='bundled_manifest_declared_versions')
            break
        except (OSError, ValueError, KeyError):
            continue
    return dict(format='CDRipperPro-verification-1', version=UA_VER, mode=mode, tools=tools,
                started_utc=datetime.now(timezone.utc).isoformat(), drive=drive, toc=toc,
                options=options, read_method='freaccmd（未驗收為安全讀取）',
                offset=dict(status='not_calibrated', samples=None),
                read_speed=dict(requested_x=options.get('read_speed') or None, actual_x=None, configured=False,
                                hardware_enforced_verified=False),
                accuraterip=dict(status='not_integrated'),
                media_quality_scan=dict(status='not_supported_by_current_backend'),
                limitations=['雙次一致只表示當次讀取結果一致；光碟機快取尚未驗收。',
                             '完成讀取不表示光碟沒有實體損壞；未檢測資料軌、HTOA 與媒體品質。'])


def report_text(report):
    lines = [f"CDRipperPro {report['version']}｜CD 讀取／校驗報告", f"光碟機：{report['drive']}",
             f"開始：{report['started_utc']}", '偏移：未自動校正｜線上 AccurateRip：未啟用｜媒體品質掃描：未驗收',
             '雙次一致僅表示重現性，不保證光碟無損。無損編碼比對只檢查轉檔，不驗證 CD 內容正確。']
    lines.append('CD 讀取倍速要求：'+read_speed_label(report['options'].get('read_speed', 0))+'；實際裝置倍速未取得。')
    if report['mode'] == 'rip':
        lines.append('擷取讀取偏移：'+json.dumps(report['offset'], ensure_ascii=False))
    states = {'not_requested': '未執行', 'pending': '未完成', 'completed': '讀取完成',
              'match': '一致', 'mismatch': '不一致', 'not_applicable': '不適用',
              'success': '成功', 'failed': '失敗', 'cancelled': '取消', 'skipped': '略過'}
    for row in report['result']['items']:
        check = row.get('verification', {})
        lines.append(f"第 {row['track']['num']} 軌｜{row['track']['title']}｜{cd_track_status(row)}"
                     f"｜讀取：{states.get(check.get('read'), '未完成')}"
                     f"｜雙次：{states.get(check.get('double_read'), '未完成')}"
                     f"｜無損編碼比對：{states.get(check.get('lossless_compare'), '未完成')}")
        for key in ('source_pcm', 'test_pcm', 'output_pcm', 'source_pcm_before_offset', 'test_pcm_before_offset', 'offset_padding'):
            if check.get(key): lines.append(f"  {key}：{json.dumps(check[key], ensure_ascii=False)}")
        if row.get('reason'): lines.append('  '+row['reason'])
        if check.get('lossless_reason'): lines.append('  '+check['lossless_reason'])
        if check.get('suspicious_position'): lines.append('  PCM 差異起點（非壞扇區判定）：'+json.dumps(check['suspicious_position'], ensure_ascii=False))
        if check.get('extra_reads'): lines.append('  額外重讀（實驗，不提升為安全讀取通過）：'+json.dumps(check['extra_reads'], ensure_ascii=False))
    if report.get('health_settings'):
        lines.append('健康檢測：不輸出／保留音檔；下列進階項目為實驗原型。')
        for key in ('health_status', 'offset', 'accuraterip', 'ctdb', 'media_quality_scan'):
            if key in report: lines.append(key+'：'+json.dumps(report[key], ensure_ascii=False))
    lines.extend(report['limitations'])
    return '\n'.join(lines)+'\n'


def save_report(report, folder):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    base = datetime.now().strftime('%Y%m%d-%H%M%S-')+uuid.uuid4().hex
    paths = [folder/(base+suffix) for suffix in ('.json', '.txt')]
    # 報告以獨立新檔寫入；JSON 是完整資料，TXT 寫入失敗也不能刪掉已完成的 JSON。
    for path, content in zip(paths, (json.dumps(report, ensure_ascii=False, indent=2), report_text(report))):
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=folder, prefix='report-', suffix='.tmp', delete=False) as stream:
            stage = Path(stream.name)
            try:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            except BaseException:
                stream.close()
                stage.unlink(missing_ok=True)
                raise
        try:
            publish(stage, path)
        finally:
            stage.unlink(missing_ok=True)
    return [str(path) for path in paths]
