"""保留原有建置入口；實作位於 scripts/build_release.py。"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT/'scripts'))
sys.pycache_prefix = str(ROOT/'temp/python-cache')
from scripts.build_release import main

if __name__ == '__main__': main()
