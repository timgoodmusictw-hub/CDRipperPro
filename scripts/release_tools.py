"""依版本／雜湊保留清單產生發布 tools，保留原始完整工具包。"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]


def prepare_tools():
    manifest = json.loads((ROOT / 'build_config/tool-manifest.json').read_text(encoding='utf-8'))
    destination = (ROOT / 'temp/build/phase2-tools').resolve()
    if not destination.is_relative_to((ROOT / 'temp/build').resolve()): raise ValueError('發布暫存位置不正確')
    expected = {entry['path'] for entry in manifest['files']}
    if destination.exists():
        actual = {p.relative_to(destination).as_posix() for p in destination.rglob('*') if p.is_file()}
        if actual - expected: raise ValueError('發布暫存目錄含未知檔案，請先人工核對')
    size = 0
    for entry in manifest['files']:
        source = (ROOT / 'tools' / entry['path']).resolve()
        if not source.is_relative_to((ROOT / 'tools').resolve()): raise ValueError('工具路徑超出 tools')
        if hashlib.sha256(source.read_bytes()).hexdigest() != entry['sha256']:
            raise ValueError(f'工具雜湊不同，請核對版本後更新保留清單：{entry["path"]}')
        target = destination / entry['path']
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists() or hashlib.sha256(target.read_bytes()).hexdigest() != entry['sha256']:
            shutil.copy2(source, target)
        size += target.stat().st_size
    return destination, dict(files=len(expected), bytes=size, original_bytes=manifest['original_bytes'])


if __name__ == '__main__':
    argparse.ArgumentParser(description=__doc__).parse_args()
    folder, summary = prepare_tools()
    print(json.dumps(dict(directory=str(folder), **summary)))
