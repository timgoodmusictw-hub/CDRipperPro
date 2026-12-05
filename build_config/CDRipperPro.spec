# -*- mode: python ; coding: utf-8 -*-


import os
import sys
from pathlib import Path
ROOT = Path(SPECPATH).parent
sys.path.insert(0, str(ROOT/'scripts'))
from release_tools import prepare_tools
tool_root, _ = prepare_tools()
onefile = os.environ.get('CDRIPPERPRO_BUNDLE_MODE') == 'onefile'

a = Analysis(
    [str(ROOT/'main.py')],
    pathex=[str(ROOT/'src')],
    binaries=[],
    # docs/ 不在公開版本庫中；有第三方說明時才一併收入。
    datas=[(str(tool_root), 'tools'), (str(ROOT/'build_config/tool-manifest.json'), '.'),
           (str(ROOT/'licenses'), 'licenses')] +
          ([(str(ROOT/'docs/THIRD_PARTY.md'), '.')] if (ROOT/'docs/THIRD_PARTY.md').is_file() else []),
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['IPython', 'numpy', 'matplotlib', 'pytest', 'pandas', 'cryptography', 'OpenSSL',
              'bcrypt', 'chardet', 'brotli', 'brotlicffi', 'zstandard', 'socks'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

common = dict(name='CDRipperPro', debug=False, bootloader_ignore_signals=False, strip=False,
              upx=False, console=False, disable_windowed_traceback=False,
              version=str(Path(SPECPATH)/'version_info.txt'), uac_admin=False)
if onefile:
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], **common)
else:
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, **common)
    coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='CDRipperPro')
