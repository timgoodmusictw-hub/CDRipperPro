"""以獨立 fre:ac 工作目錄套用 CD 讀取偏移與倍速，不寫入使用者的 freac.xml。"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import wave
from xml.etree import ElementTree as ET
import zlib

from utils import resource_path, user_data_dir

CD_READ_SPEED_CHOICES = {'自動（後端預設）': 0, **{f'{n}×': n for n in range(4, 49, 4)}}


def validate_read_speed(value):
    if type(value) is not int or value not in CD_READ_SPEED_CHOICES.values():
        raise ValueError('CD 讀取倍速請選自動或 4～48 倍（每 4 倍一級）')
    return value


def read_speed_label(value):
    validate_read_speed(value)
    return '自動（後端預設）' if value == 0 else f'{value}×'


def validate_read_offset(value):
    if type(value) is not int or not -2940 <= value <= 2940:
        raise ValueError('擷取讀取偏移必須是 -2940～2940 的整數取樣值')
    return value


def offset_configuration(name, samples, read_speed=0):
    validate_read_offset(samples)
    validate_read_speed(read_speed)
    if (samples or read_speed) and (not isinstance(name, str) or not name.strip()):
        raise ValueError('無法確認 fre:ac 光碟機名稱，未套用讀取偏移／倍速')
    root = ET.Element('ConfigFile')
    ET.SubElement(root, 'configuration', name='default')
    profile = ET.SubElement(root, 'configuration', name='BoCA::CDRipperProRead')
    section = ET.SubElement(profile, 'section', name='Ripper')
    # Windows smooth::String::ComputeCRC32 使用 wchar_t（UTF-16LE），保留內部空白。
    device_id = f'{zlib.crc32((name or "").encode("utf-16le")):08x}'
    ET.SubElement(section, 'value', name='UseOffsetDrive-'+device_id).text = str(int(samples != 0))
    ET.SubElement(section, 'value', name='ReadOffsetDrive-'+device_id).text = str(samples)
    ET.SubElement(section, 'value', name='RippingSpeedDrive-'+device_id).text = str(read_speed)
    raw = ET.SubElement(root, 'configuration', name='BoCA::CDRipperProRaw')
    raw_section = ET.SubElement(raw, 'section', name='Ripper')
    ET.SubElement(raw_section, 'value', name='UseOffsetDrive-'+device_id).text = '0'
    ET.SubElement(raw_section, 'value', name='RippingSpeedDrive-'+device_id).text = str(read_speed)
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)


def apply_last_track_offset(path, samples, expected_frames, cancelled=lambda: False):
    """完整原始末軌先驗長度，再位移及補靜音；不替截斷的來源補齊。"""
    validate_read_offset(samples)
    if samples <= 0:
        raise ValueError('末軌補值只接受正讀取偏移')
    path = Path(path)
    with tempfile.NamedTemporaryFile(prefix='offset-', suffix='.wav', dir=path.parent, delete=False) as stream:
        stage = Path(stream.name)
    try:
        with wave.open(str(path), 'rb') as source:
            if (source.getnchannels(), source.getsampwidth(), source.getframerate(), source.getcomptype()) != (2, 2, 44100, 'NONE'):
                raise ValueError('偏移處理需要 44.1 kHz／16 bit／雙聲道 PCM')
            if source.getnframes() != expected_frames or expected_frames <= 0:
                raise ValueError('原始末軌長度與 TOC 不符，禁止補值')
            skip = min(samples, expected_frames)
            if len(source.readframes(skip)) != skip*4:
                raise ValueError('原始末軌 PCM 不完整，禁止補值')
            with wave.open(str(stage), 'wb') as target:
                target.setparams(source.getparams())
                remaining = expected_frames-skip
                while remaining:
                    if cancelled(): raise InterruptedError('已取消偏移處理')
                    count = min(65536, remaining)
                    block = source.readframes(count)
                    if len(block) != count*4:
                        raise ValueError('原始末軌 PCM 不完整，禁止補值')
                    target.writeframesraw(block)
                    remaining -= count
                if cancelled(): raise InterruptedError('已取消偏移處理')
                target.writeframesraw(bytes(skip*4))
        if cancelled(): raise InterruptedError('已取消偏移處理')
        os.replace(stage, path)
        return skip
    finally:
        stage.unlink(missing_ok=True)


@contextmanager
def cd_read_configuration(engine, samples, read_speed=0):
    config = offset_configuration(getattr(engine, '_last_freac_drive_name', None), samples, read_speed)
    manifest_path = 'tool-manifest.json' if getattr(sys, 'frozen', False) else 'build_config/tool-manifest.json'
    manifest = json.loads(Path(resource_path(manifest_path)).read_text(encoding='utf-8'))
    folder = user_data_dir()/'temp'
    folder.mkdir(parents=True, exist_ok=True)
    original = engine.freac_path
    with tempfile.TemporaryDirectory(prefix='cd-reader-', dir=folder) as temporary:
        work = Path(temporary)
        for entry in manifest['files']:
            relative = Path(entry['path'])
            if relative.suffix.lower() not in ('.dll', '.exe') or relative.name in ('ffmpeg.exe', 'discid.dll'):
                continue
            source, target = Path(original).parent/relative, work/relative
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.link(source, target)
            except OSError:
                shutil.copy2(source, target)
        (work/'freac.xml').write_bytes(config)
        try:
            engine.freac_path = str(work/'freaccmd.exe')
            engine._cd_config_args = ['--config=CDRipperProRead']
            yield
        finally:
            engine.freac_path = original
            engine._cd_config_args = []
