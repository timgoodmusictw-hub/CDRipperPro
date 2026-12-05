"""Windows：python build_release.py [--mode onedir|onefile]。"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import shutil
import sys
import time
from release_tools import prepare_tools


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=['onedir', 'onefile'], default='onedir')
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    _, tools = prepare_tools()
    start = time.monotonic()
    env = dict(os.environ, CDRIPPERPRO_BUNDLE_MODE=args.mode, PYTHONIOENCODING='utf-8',
               PYTHONPYCACHEPREFIX=str(root/'temp/python-cache'))
    subprocess.run([sys.executable, '-m', 'PyInstaller', '--noconfirm', '--distpath', f'dist/phase2-{args.mode}',
                    '--workpath', f'temp/build/phase2-{args.mode}', 'build_config/CDRipperPro.spec'], cwd=root, env=env, check=True)
    folder = root / f'dist/phase2-{args.mode}'
    package = folder if args.mode == 'onefile' else folder/'CDRipperPro'
    shutil.copy2(root/'build_config/release-readme.txt', package/'使用說明.txt')
    # 有 docs/ 時附上使用說明；公開版本庫不含 docs/，改附 README。
    docs = package/'documents'
    if (root/'docs').is_dir():
        shutil.copytree(root/'docs', docs, dirs_exist_ok=True)
    else:
        docs.mkdir(exist_ok=True)
        shutil.copy2(root/'README.md', docs/'README.md')
    report = dict(mode=args.mode, seconds=round(time.monotonic()-start, 2), tools=tools,
                  bytes=sum(p.stat().st_size for p in folder.rglob('*') if p.is_file()),
                  python=sys.version, command=f'python build_release.py --mode {args.mode}')
    reports = root/'reports/build'
    reports.mkdir(parents=True, exist_ok=True)
    (reports/f'build-{args.mode}.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))


if __name__ == '__main__': main()
