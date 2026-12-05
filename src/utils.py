import sys
import os
import re
import tempfile
import json
import ctypes
import time
from string import Formatter
from pathlib import Path
from config import DEFAULT_FILENAME_TEMPLATE

FILENAME_FIELDS = {
    'track': '曲號', 'title': '曲名', 'artist': '歌曲演出者', 'albumartist': '專輯演出者',
    'album': '專輯名稱', 'disc': '碟號', 'year': '年份（前四碼）', 'date': '完整日期欄位',
    'genre': '流派', 'total_tracks': '總曲數', 'total_discs': '總碟數',
}
NUMERIC_FILENAME_FIELDS = {'track', 'disc', 'total_tracks', 'total_discs'}


def get_cd_drives():
    if os.name != 'nt': return []
    get_type = ctypes.windll.kernel32.GetDriveTypeW
    get_type.argtypes = [ctypes.c_wchar_p]
    get_type.restype = ctypes.c_uint
    return [f'{letter}:' for letter in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ' if get_type(f'{letter}:\\') == 5]


def validate_filename_template(template):
    if not isinstance(template, str) or not template.strip() or len(template) > 500:
        raise ValueError('檔名格式不可空白，且不得超過 500 字元')
    if '/' in template or '\\' in template or any(ord(c) < 32 for c in template):
        raise ValueError('檔名格式只設定檔名，不支援資料夾、換行或路徑分隔符號')
    if template.rstrip().lower().endswith(('.mp3', '.m4a', '.flac', '.wav')):
        raise ValueError('副檔名會依音檔格式自動附加，請勿在格式中再輸入副檔名')
    try:
        parts = list(Formatter().parse(template))
    except ValueError as exc:
        raise ValueError('檔名格式的大括號不完整') from exc
    for _, field, spec, conversion in parts:
        if field is None:
            continue
        if field not in FILENAME_FIELDS:
            raise ValueError(f'不支援的代號 {{{field}}}；請按「格式說明」查看可用代號')
        if conversion or (spec and (field not in NUMERIC_FILENAME_FIELDS or not re.fullmatch(r'0[1-6]d', spec))):
            raise ValueError('只有曲號、碟號及總數可用 :02d 等補零格式（寬度 1–6）；不支援其他格式指令')
    return parts


def format_track_filename(template, values, extension):
    parts = validate_filename_template(template)
    result = []
    for literal, field, spec, _ in parts:
        result.append(literal)
        if field is not None:
            value = values.get(field, '')
            if value in ('', None):
                result.append('')
            elif field in NUMERIC_FILENAME_FIELDS:
                if not str(value).isdigit() or int(value) < 1:
                    raise ValueError(f'{FILENAME_FIELDS[field]}必須是正整數')
                result.append(format(int(value), spec))
            else:
                result.append(str(value))
    extension = str(extension).lower().lstrip('.')
    if extension not in ('mp3', 'flac', 'm4a', 'wav'):
        raise ValueError('不支援的副檔名')
    return sanitize_filename(''.join(result)) + '.' + extension


def load_filename_template():
    try:
        data = json.loads((user_data_dir() / 'settings.json').read_text(encoding='utf-8'))
        value = data.get('filename_template', DEFAULT_FILENAME_TEMPLATE)
        validate_filename_template(value)
        return value
    except (OSError, ValueError, AttributeError):
        return DEFAULT_FILENAME_TEMPLATE


def save_filename_template(template):
    validate_filename_template(template)
    save_settings({'filename_template': template})


def load_settings():
    try:
        value = json.loads((user_data_dir() / 'settings.json').read_text(encoding='utf-8'))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def replace_json_file(source, target):
    # Windows 的短暫開檔可能阻止原子替換；不刪除舊紀錄，也不變更檔案權限。
    delays = (0.05, 0.1, 0.2, 0.4, 0.8)
    for attempt in range(len(delays) + 1):
        try:
            os.replace(source, target)
            return
        except OSError as exc:
            if os.name != 'nt' or getattr(exc, 'winerror', None) not in (5, 32, 33) or attempt == len(delays):
                raise
            time.sleep(delays[attempt])


def save_settings(updates):
    root = user_data_dir()
    target = root / 'settings.json'
    try:
        data = json.loads(target.read_text(encoding='utf-8'))
        if not isinstance(data, dict): data = {}
    except (OSError, ValueError):
        data = {}
    data.update(updates)
    fd, name = tempfile.mkstemp(prefix='settings-', suffix='.tmp', dir=root)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        replace_json_file(name, target)
    finally:
        if os.path.exists(name): os.unlink(name)


def natural_filename_key(filepath):
    """依資料夾與檔名中的數字排序，避免 1、10、2 的曲序。"""
    return (os.path.dirname(os.path.abspath(filepath)).casefold(),
            tuple(int(part) if part.isdigit() else part.casefold()
                  for part in re.split(r'(\d+)', os.path.basename(filepath))))

def resource_path(relative_path):
    """ 取得資源的絕對路徑 (支援 PyInstaller 打包) """
    try:
        base_path = sys._MEIPASS
    except Exception:
        base_path = str(Path(__file__).resolve().parents[1])
    return os.path.join(base_path, relative_path)

def sanitize_filename(name):
    """產生 Windows 可用的單一名稱，拒絕空值與相對目錄。"""
    value = re.sub(r'[\x00-\x1f<>:"/\\|?*]', '', str(name)).strip().rstrip('. ')
    if not value or str(name).strip() in ('.', '..'):
        raise ValueError('檔名或目錄名稱不可為空白、. 或 ..')
    if re.fullmatch(r'(CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|CLOCK\$|COM[1-9¹²³]|LPT[1-9¹²³])', value.split('.')[0].rstrip(' '), re.I):
        value = '_' + value
    return value.encode('utf-16-le')[:320].decode('utf-16-le', errors='ignore').rstrip('. ')


def contained_path(root, *parts):
    root = Path(root).resolve()
    target = root.joinpath(*parts)
    resolved = target.resolve()
    if not resolved.is_relative_to(root) or resolved == root:
        raise ValueError('輸出路徑必須位於指定目錄內')
    if os.name == 'nt' and len(str(target).encode('utf-16-le')) // 2 > 240:
        raise ValueError('輸出路徑過長，請縮短目錄或曲名（上限 240 字元）')
    return target


def user_data_dir():
    base = os.environ.get('CDRIPPERPRO_DATA_DIR')
    if not base:
        base = os.path.join(os.environ.get('LOCALAPPDATA', tempfile.gettempdir()), 'CDRipperPro2')
    path = Path(base).resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path
