#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""安装/卸载界面回归: 100%–200% DPI 缩放下底部按钮始终可见，不弹出/不执行安装。

    python packaging/test_installer_gui.py
"""
from __future__ import annotations
import sys, time, tkinter as tk
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import installer
if hasattr(sys.stdout, 'reconfigure'):
    try: sys.stdout.reconfigure(encoding='utf-8')
    except Exception: pass
PASS = 0; FAIL = 0; ERRORS = []
def check(name, cond, detail=''):
    global PASS, FAIL
    if cond: PASS += 1; print('  PASS  ' + name)
    else: FAIL += 1; ERRORS.append(name + ' :: ' + detail); print('  FAIL  ' + name + '  ' + detail)

def find_button(root, text):
    stack = [root]
    while stack:
        w = stack.pop(); stack.extend(w.winfo_children())
        if w.winfo_class() == 'TButton' and str(w.cget('text')) == text: return w
    return None

def visible_inside(root, button):
    if not (button and button.winfo_ismapped() and button.winfo_width() > 20 and button.winfo_height() > 10): return False
    return (button.winfo_rootx() >= root.winfo_rootx()
            and button.winfo_rooty() + button.winfo_height() <= root.winfo_rooty() + root.winfo_height()
            and button.winfo_rootx() + button.winfo_width() <= root.winfo_rootx() + root.winfo_width())

def main():
    import tempfile
    version = installer.app_version()
    print('[GUI] 安装/卸载窗口高 DPI 按钮可见性回归（v{}）'.format(version))
    src = (HERE / 'installer.py').read_text(encoding='utf-8')
    check('安装界面按实际内容请求高度(不写死 620x480)', '_fit_window(root, 620, 480)' in src and 'root.geometry("620x480")' not in src)
    check('卸载界面同样按实际内容请求高度', '_fit_window(root, 520, 300)' in src and 'root.geometry("520x300")' not in src)
    check('底部按钮栏先于内容固定', src.count('footer.pack(fill="x", side="bottom")') == 2)
    orig = tk.Tk
    class ProbeTk(orig):
        captured = []; target = 1.0
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw); self.tk.call('tk', 'scaling', self.target); ProbeTk.captured.append(self)
        def mainloop(self, n=0):
            self.update_idletasks(); self.update()
    tk.Tk = ProbeTk
    tmp = Path(tempfile.mkdtemp(prefix='jst_gui_test_'))
    try:
        for pct, scaling in ((100, 1.3333333), (125, 1.6666667), (150, 2.0), (175, 2.3333333), (200, 2.6666667)):
            ProbeTk.target = scaling; ProbeTk.captured = []
            installer.run_gui_install(version, tmp / 'unused_payload.zip', tmp / 'gui_never_install')
            root = ProbeTk.captured[0]
            try:
                root.update_idletasks(); root.update(); b = find_button(root, '开始安装'); ok = visible_inside(root, b)
                check('安装程序 {}%：开始安装按钮可见且在窗口内'.format(pct), ok, 'root={}x{} req={}x{}'.format(root.winfo_width(), root.winfo_height(), root.winfo_reqwidth(), root.winfo_reqheight()))
            finally: root.destroy()
            ProbeTk.captured = []
            installer.run_gui_uninstall(version, tmp / 'gui_never_install')
            root = ProbeTk.captured[0]
            try:
                root.update_idletasks(); root.update(); b = find_button(root, '卸载'); ok = visible_inside(root, b)
                check('卸载程序 {}%：卸载按钮可见且在窗口内'.format(pct), ok, 'root={}x{} req={}x{}'.format(root.winfo_width(), root.winfo_height(), root.winfo_reqwidth(), root.winfo_reqheight()))
            finally: root.destroy()
    finally:
        tk.Tk = orig
        import shutil; shutil.rmtree(str(tmp), ignore_errors=True)
    print('通过 {} 项, 失败 {} 项'.format(PASS, FAIL))
    if ERRORS: print('失败明细: ' + ' | '.join(ERRORS))
    return 0 if FAIL == 0 else 1

if __name__ == '__main__':
    import sys as _sys; _sys.exit(main())
