"""曲風清理與使用者的曲風歷史。"""
import json
import os
import re
import tempfile
import unicodedata
from pathlib import Path
from utils import user_data_dir, replace_json_file


MISSING_GENRES = {
    '', 'unknown', 'unknowngenre', 'undefined', 'unspecified', 'unclassified',
    'uncategorized', 'uncategorised', 'none', 'null', 'na', 'notavailable',
    'notspecified', 'notset', 'nogenre', '未知', '未知曲風', '未知流派',
    '未知類型', '不明', '不詳', '未分類', '未設定', '無資料', '無曲風', '未提供',
}


def clean_genre(value):
    if not isinstance(value, str):
        return ''
    value = value.strip()
    key = unicodedata.normalize('NFKC', value).casefold()
    key = re.sub(r'[\s._/\\()\[\]{}:：?？—-]+', '', key)
    return '' if key in MISSING_GENRES else value


def unique_genres(values):
    result, seen = [], set()
    for value in values:
        value = clean_genre(value)
        key = unicodedata.normalize('NFKC', value).casefold()
        if value and key not in seen:
            result.append(value)
            seen.add(key)
    return result


def load_genre_history():
    path = user_data_dir() / 'genre-history.json'
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except FileNotFoundError:
        return []
    if not isinstance(data, list) or any(not isinstance(item, str) for item in data):
        raise ValueError('曲風歷史必須是 JSON 字串清單；請保留原檔並檢查內容。')
    return unique_genres(data)


def remember_genres(values):
    incoming = unique_genres(values)
    if not incoming:
        return
    previous = load_genre_history()
    merged = unique_genres(incoming + previous)
    if merged == previous:
        return
    path = user_data_dir() / 'genre-history.json'
    fd, name = tempfile.mkstemp(prefix='genres-', suffix='.json', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(merged, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        replace_json_file(Path(name), path)
    finally:
        Path(name).unlink(missing_ok=True)
