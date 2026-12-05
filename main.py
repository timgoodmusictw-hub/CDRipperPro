"""音樂工作區；發布使用 python build_release.py，依保留清單收集工具。"""

import ctypes
import sys
from pathlib import Path
if not getattr(sys, 'frozen', False):
    project_root = Path(__file__).resolve().parent
    sys.path.insert(0, str(project_root/'src'))
    sys.pycache_prefix = str(project_root/'temp/python-cache')
import tkinter as tk
from tkinter import ttk
from ui import RipperGUI


def main():
    if len(sys.argv) in (4, 5) and sys.argv[1] == '--health-probe':
        import json
        from cd_hardware import probe_drive
        try: result = probe_drive(sys.argv[2], int(sys.argv[4]) if len(sys.argv) == 5 else None)
        except (OSError, ValueError) as exc: result = dict(status='unavailable', reason=str(exc), reliability_validated=False)
        Path(sys.argv[3]).write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8')
        return 0
    if len(sys.argv) == 3 and sys.argv[1] == '--self-test':
        from release_checks import self_test
        return self_test(sys.argv[2])
    if sys.platform == 'win32':
        try: ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError): pass
    root = tk.Tk()
    style = ttk.Style(root)
    try: style.theme_use('vista')
    except tk.TclError: style.theme_use('clam')
    app = RipperGUI(root)
    root.after(400, app.maybe_run_setup_wizard)  # 第一次使用時開啟設定精靈
    try: root.mainloop()
    finally: app.meta_mgr.close()
    return 0


if __name__ == '__main__': sys.exit(main())
