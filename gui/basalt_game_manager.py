#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Basalt 游戏模式管家 — 主窗口 + 悬浮窗 + 托盘

悬浮窗：置顶小条，可拖动，右键菜单（游戏模式 ON/OFF、探测、主窗口、日志、退出）
      游戏模式下自动变成不可交互（鼠标穿透，交给游戏）
主窗口：关闭按钮 → 隐藏到托盘；游戏模式激活时也自动藏到托盘
托盘：显示主窗口 / 游戏模式 ON/OFF / 退出
"""
import ctypes
import json
import os
import subprocess
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext

try:
    import pystray
    from PIL import Image, ImageDraw
    HAS_TRAY = True
except Exception:
    HAS_TRAY = False

try:
    import scan_games
except Exception:
    scan_games = None

DETECT_PS1 = os.environ.get("BASALT_DETECT_PS1", r"D:/Tools/detect-game.ps1")
WSL = ["wsl.exe", "-e", "bash", "-lc"]
NO_WINDOW = 0x08000000

# ── hook watcher（事件驱动检测）的启停：归 GUI 管 ──────────────
HOOK_SCRIPT = os.environ.get("BASALT_HOOK_SCRIPT", r"D:\Tools\basalt-hook-watcher.py")
HOOK_PIDFILE = os.environ.get("BASALT_HOOK_PIDFILE",
                              os.path.join(os.path.dirname(HOOK_SCRIPT), "basalt-hook.pid"))


def hook_pid():
    """活着的 hook watcher PID（PID 文件 + mtime 心跳 + OpenProcess 校验），否则 None"""
    try:
        st = os.stat(HOOK_PIDFILE)
        if time.time() - st.st_mtime > 30:      # 心跳过期 → 当它死了（防 PID 复用）
            return None
        with open(HOOK_PIDFILE) as f:
            pid = int(f.read().strip())
    except Exception:
        return None
    try:
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, pid)
        if h:
            k32.CloseHandle(h)
            return pid
    except Exception:
        pass
    return None


def _find_pythonw():
    import glob
    import shutil
    env = os.environ.get("BASALT_PYTHONW", "")
    if env and os.path.exists(env):
        return env
    for n in ("pythonw", "pythonw.exe"):
        p = shutil.which(n)
        if p:
            return p
    for n in ("python", "python.exe"):
        p = shutil.which(n)
        if p:
            w = os.path.join(os.path.dirname(p), "pythonw.exe")
            return w if os.path.exists(w) else p
    la = os.environ.get("LOCALAPPDATA", "")
    cands = []
    if la:
        cands += glob.glob(os.path.join(la, "hermes", "tools", "python-*", "pythonw.exe"))
        cands += glob.glob(os.path.join(la, "Programs", "Python", "Python*", "pythonw.exe"))
    cands += glob.glob(r"C:\Python*\pythonw.exe")
    for c in cands:
        if os.path.exists(c):
            return c
    return None


def hook_start():
    """起 hook watcher（无窗），等 PID 文件出现"""
    if hook_pid():
        return True
    py = _find_pythonw()
    if not py or not os.path.exists(HOOK_SCRIPT):
        return False
    try:
        subprocess.Popen([py, HOOK_SCRIPT],
                         creationflags=NO_WINDOW | 0x00000008 | 0x00000200,
                         close_fds=True)
    except Exception:
        return False
    for _ in range(25):
        time.sleep(0.15)
        if hook_pid():
            return True
    return False


def hook_stop():
    pid = hook_pid()
    if pid:
        try:
            subprocess.run(["taskkill", "/F", "/PID", str(pid)],
                           capture_output=True, creationflags=NO_WINDOW)
        except Exception:
            pass
    try:
        os.remove(HOOK_PIDFILE)
    except OSError:
        pass

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020


def wsl(cmd, timeout=90, inp=None):
    try:
        p = subprocess.run(WSL + [cmd], capture_output=True, text=True, timeout=timeout,
                           input=inp, encoding="utf-8", errors="replace",
                           creationflags=NO_WINDOW)
        return (p.stdout or "").strip()
    except Exception as e:
        return "__ERR__%s" % e


def ps_detect():
    try:
        p = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                            "-File", DETECT_PS1], capture_output=True, text=True,
                           timeout=20, encoding="utf-8", errors="replace",
                           creationflags=NO_WINDOW)
        lines = (p.stdout or "").strip().splitlines()
        return json.loads(lines[-1]) if lines else {}
    except Exception:
        return {}


class FloatingWidget(tk.Toplevel):
    """顶部置顶小条；游戏模式下 click-through。"""

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.attributes("-alpha", 0.92)
        self.configure(bg="#1c1c1c")

        sw = self.winfo_screenwidth()
        self.geometry("270x32+%d+%d" % (max(0, sw - 310), 48))

        self.lbl = tk.Label(self, text="● 初始化…", bg="#1c1c1c", fg="#dddddd",
                            font=("Microsoft YaHei", 10), padx=10, anchor="w")
        self.lbl.pack(fill="both", expand=True)

        self.menu = tk.Menu(self, tearoff=0)
        self.menu.add_command(label="游戏模式 ON", command=lambda: app.do_mode("on"))
        self.menu.add_command(label="游戏模式 OFF", command=lambda: app.do_mode("off"))
        self.menu.add_separator()
        self.menu.add_command(label="立即探测", command=app.probe_click)
        self.menu.add_command(label="显示主窗口", command=app.show_main)
        self.menu.add_command(label="打开日志", command=app.show_log)
        self.menu.add_separator()
        self.menu.add_command(label="退出", command=app.quit_all)

        self._drag = None
        self._click_through = False
        self.lbl.bind("<Button-1>", self._press)
        self.lbl.bind("<B1-Motion>", self._drag_move)
        self.lbl.bind("<Button-3>", self._menu)

    def _press(self, e):
        if self._click_through:
            return
        self._drag = (e.x_root - self.winfo_x(), e.y_root - self.winfo_y())

    def _drag_move(self, e):
        if self._drag is None or self._click_through:
            return
        x = e.x_root - self._drag[0]
        y = e.y_root - self._drag[1]
        self.geometry("+%d+%d" % (x, y))

    def _menu(self, e):
        if self._click_through:
            return
        try:
            self.menu.tk_popup(e.x_root, e.y_root)
        finally:
            self.menu.grab_release()

    def set_click_through(self, on: bool):
        """游戏模式：鼠标穿透。普通模式：可交互。"""
        if on == self._click_through:
            return
        try:
            self.update_idletasks()
            u32 = ctypes.windll.user32
            hwnd = u32.GetParent(self.winfo_id()) or self.winfo_id()
            style = u32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            if on:
                style |= (WS_EX_LAYERED | WS_EX_TRANSPARENT)
            else:
                style &= ~WS_EX_TRANSPARENT
            u32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
            self._click_through = on
        except Exception:
            pass

    def update_state(self, d):
        if not d:
            self.lbl.configure(text="× 状态获取失败", fg="#ff8888")
            return
        if d.get("game_mode"):
            self.lbl.configure(text="游戏模式（不可交互）", fg="#7fd4ff")
        elif d.get("basalt") == "loaded":
            self.lbl.configure(text="● Basalt 已加载", fg="#7fe07f")
        elif d.get("basalt") == "unloaded":
            self.lbl.configure(text="○ Basalt 已卸载", fg="#bbbbbb")
        else:
            self.lbl.configure(text="× Basalt 无响应", fg="#ff8888")


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Basalt 游戏模式管家")
        self.geometry("780x840")
        self.minsize(680, 700)
        self._busy = False
        self._hidden_by_game = False
        self._quitting = False
        self.tray = None

        st = ttk.Style(self)
        try:
            st.theme_use("vista")
        except Exception:
            pass

        # ── 状态区 ──────────────────────────────
        frm = ttk.LabelFrame(self, text="状态", padding=8)
        frm.pack(fill="x", padx=10, pady=(10, 4))
        self.lbl_mode = ttk.Label(frm, text="游戏模式：…", font=("Microsoft YaHei", 13, "bold"))
        self.lbl_mode.grid(row=0, column=0, columnspan=2, sticky="w")
        self.lbl_basalt = ttk.Label(frm, text="Basalt：…")
        self.lbl_basalt.grid(row=1, column=0, sticky="w", pady=2)
        self.lbl_proxy = ttk.Label(frm, text="代理：…")
        self.lbl_proxy.grid(row=1, column=1, sticky="w", pady=2)
        self.lbl_gpu = ttk.Label(frm, text="显存：…")
        self.lbl_gpu.grid(row=2, column=0, sticky="w", pady=2)
        self.lbl_time = ttk.Label(frm, text="")
        self.lbl_time.grid(row=2, column=1, sticky="w", pady=2)
        self.var_hook = tk.BooleanVar(value=True)
        self.chk_hook = ttk.Checkbutton(frm, text="事件驱动监测（hook）", variable=self.var_hook,
                                        command=self._hook_toggle)
        self.chk_hook.grid(row=3, column=0, sticky="w", pady=2)
        self.lbl_hook = ttk.Label(frm, text="hook：…")
        self.lbl_hook.grid(row=3, column=1, sticky="w", pady=2)
        frm.columnconfigure(1, weight=1)

        # ── 按钮区 ──────────────────────────────
        bf = ttk.Frame(self)
        bf.pack(fill="x", padx=10, pady=4)
        self.btn_on = ttk.Button(bf, text="游戏模式 ON", command=lambda: self.do_mode("on"))
        self.btn_on.pack(side="left", padx=2)
        self.btn_off = ttk.Button(bf, text="游戏模式 OFF", command=lambda: self.do_mode("off"))
        self.btn_off.pack(side="left", padx=2)
        self.btn_probe = ttk.Button(bf, text="立即探测", command=self.probe_click)
        self.btn_probe.pack(side="left", padx=2)
        ttk.Button(bf, text="刷新", command=self.refresh).pack(side="left", padx=2)
        ttk.Button(bf, text="日志", command=self.show_log).pack(side="left", padx=2)
        ttk.Button(bf, text="扫描本机游戏", command=self.scan_click).pack(side="left", padx=2)
        ttk.Button(bf, text="隐藏到托盘", command=self.hide_to_tray).pack(side="right", padx=2)

        self.lbl_probe = ttk.Label(self, text="未探测", foreground="#666666")
        self.lbl_probe.pack(fill="x", padx=12, pady=(0, 4))

        # ── 名单（三页）──────────────────────────
        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=10, pady=4)
        self.txt = {}
        for fname, label in (("exempt.txt", "豁免（文游/模拟）"),
                             ("games.txt", "游戏名单"),
                             ("exclude.txt", "排除（浏览器等）"),
                             ("providers.json", "转发配置")):
            page = ttk.Frame(self.nb)
            self.nb.add(page, text=label)
            t = scrolledtext.ScrolledText(page, height=8, font=("Consolas", 10))
            t.pack(fill="both", expand=True, padx=4, pady=4)
            ttk.Button(page, text="保存 " + fname,
                       command=lambda f=fname: self.save_list(f)).pack(anchor="e", padx=4, pady=2)
            self.txt[fname] = t

        # ── 日志 ─────────────────────────────────
        lf = ttk.LabelFrame(self, text="最近日志", padding=4)
        lf.pack(fill="both", expand=True, padx=10, pady=(4, 10))
        self.txt_log = scrolledtext.ScrolledText(lf, height=10, font=("Consolas", 9),
                                                  state="disabled")
        self.txt_log.pack(fill="both", expand=True)

        # ── 悬浮窗 ───────────────────────────────
        self.floating = FloatingWidget(self)

        # ── 托盘 ─────────────────────────────────
        if HAS_TRAY:
            self._make_tray()

        # ── 关闭 = 隐藏到托盘 ────────────────────
        self.protocol("WM_DELETE_WINDOW", self.hide_to_tray)

        self.after(200, self.refresh)
        self.after(3000, self.tick)

    # ── 托盘 ───────────────────────────────────
    def _make_tray(self):
        img = Image.new("RGB", (64, 64), (28, 28, 34))
        dr = ImageDraw.Draw(img)
        dr.ellipse((10, 10, 54, 54), fill=(80, 200, 120))
        dr.ellipse((24, 24, 40, 40), fill=(28, 28, 34))
        menu = pystray.Menu(
            pystray.MenuItem("显示主窗口", lambda i, it: self._tray_call(self.show_main), default=True),
            pystray.MenuItem("游戏模式 ON", lambda i, it: self._tray_call(lambda: self.do_mode("on"))),
            pystray.MenuItem("游戏模式 OFF", lambda i, it: self._tray_call(lambda: self.do_mode("off"))),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出", lambda i, it: self._tray_call(self.quit_all)),
        )
        self.tray = pystray.Icon("basalt-manager", img, "Basalt 游戏模式管家", menu)
        threading.Thread(target=self.tray.run, daemon=True).start()

    def _tray_call(self, fn):
        try:
            self.after(0, fn)
        except Exception:
            pass

    # ── 主窗口显示/隐藏 ─────────────────────────
    def show_main(self):
        self.deiconify()
        self.lift()
        self._hidden_by_game = False

    def hide_to_tray(self):
        self.withdraw()

    def quit_all(self):
        self._quitting = True
        try:
            hook_stop()
        except Exception:
            pass
        try:
            if self.tray:
                self.tray.stop()
        except Exception:
            pass
        try:
            self.floating.destroy()
        except Exception:
            pass
        self.destroy()

    # ── 后台任务小工具 ─────────────────────────
    def _bg(self, fn):
        if self._busy:
            return
        self._busy = True
        threading.Thread(target=fn, daemon=True).start()

    def _bg_done(self, fn, *a):
        self._busy = False
        self.after(0, lambda: fn(*a))

    # 动作类（探测/模式/日志）不走 _busy：独立线程，不会被 refresh 吞掉
    def _spawn(self, fn):
        threading.Thread(target=fn, daemon=True).start()

    def _done(self, fn, *a):
        self.after(0, lambda: fn(*a))

    # ── 刷新 ───────────────────────────────────
    def refresh(self):
        self._bg(self._refresh_worker)

    def _refresh_worker(self):
        raw = wsl("python3 ~/basalt-src/status.py 2>/dev/null", timeout=20)
        data = {}
        try:
            data = json.loads(raw)
        except Exception:
            pass
        logs = wsl("tail -12 ~/basalt-game.log 2>/dev/null", timeout=10)
        self._bg_done(self._apply_status, data, logs)

    def _apply_status(self, d, logs):
        if self._quitting:
            return
        self.floating.update_state(d)
        if d:
            gm = bool(d.get("game_mode"))
            if gm:
                # 游戏模式：悬浮窗直接隐藏（全屏游戏用不到），主窗口藏到托盘
                if self.floating.state() != "withdrawn":
                    self.floating.withdraw()
                if not self._hidden_by_game:
                    if self.state() != "withdrawn":
                        self.withdraw()
                    self._hidden_by_game = True
            else:
                if self.floating.state() == "withdrawn":
                    self.floating.deiconify()
                self._hidden_by_game = False   # 不自动弹回主窗口
            self.lbl_mode.configure(text="游戏模式：%s" % ("ON（推进 OpenCodeGo）" if gm else "OFF（本地 Basalt）"))
            self.lbl_basalt.configure(text="Basalt：%s" % (d.get("basalt") or "无响应"))
            self.lbl_proxy.configure(text="代理：%s" % (d.get("proxy") or "?"))
            self.lbl_gpu.configure(text="显存：%s MiB" % (d.get("gpu") or "?"))
            self.lbl_time.configure(text="刷新于 %s" % time.strftime("%H:%M:%S"))
            hp = hook_pid()
            self.lbl_hook.configure(text=("hook：运行中 (PID %d)" % hp) if hp else "hook：已停止")
            if self.var_hook.get() and not hp:
                self._spawn(self._hook_ensure_worker)
        else:
            self.lbl_mode.configure(text="游戏模式：无法获取 WSL 状态")
        self.txt_log.configure(state="normal")
        self.txt_log.delete("1.0", "end")
        self.txt_log.insert("end", logs + "\n")
        self.txt_log.configure(state="disabled")

    # ── hook 启停 ──────────────────────────────
    def _hook_toggle(self):
        on = bool(self.var_hook.get())
        self._spawn(lambda: self._hook_toggle_worker(on))

    def _hook_toggle_worker(self, on):
        if on:
            hook_start()
        else:
            hook_stop()
        self._done(self._hook_refresh_label)

    def _hook_ensure_worker(self):
        if self.var_hook.get() and not hook_pid():
            hook_start()
        self._done(self._hook_refresh_label)

    def _hook_refresh_label(self):
        hp = hook_pid()
        if hp:
            t = "hook：运行中 (PID %d)" % hp
        elif self.var_hook.get():
            t = "hook：已停止（等待拉起）"
        else:
            t = "hook：已停止"
        self.lbl_hook.configure(text=t)

    # ── 名单读写 ───────────────────────────────
    def save_list(self, fname):
        text = self.txt[fname].get("1.0", "end")
        r = wsl("cat > ~/basalt-src/%s" % fname, timeout=15, inp=text)
        if r.startswith("__ERR__"):
            messagebox.showerror("保存失败", r)
        else:
            messagebox.showinfo("已保存", fname + " 已写入")

    # ── 按钮 ───────────────────────────────────
    def do_mode(self, what):
        self.lbl_probe.configure(text="处理中…")
        self._spawn(lambda: self._mode_worker(what))

    def _mode_worker(self, what):
        out = wsl("basalt-game %s 2>&1" % what, timeout=420)
        self._done(self._after_mode, out)

    def _after_mode(self, out):
        self.lbl_probe.configure(text="操作返回：" + out.replace("\n", " ")[:200])
        self.refresh()

    def probe_click(self):
        self.lbl_probe.configure(text="探测中…")
        self._spawn(self._probe_worker)

    def _probe_worker(self):
        d = ps_detect()
        lastlog = wsl("tail -1 ~/basalt-game.log 2>/dev/null", timeout=10)
        self._done(self._apply_probe, d, lastlog)

    def _apply_probe(self, d, lastlog):
        if not d:
            self.lbl_probe.configure(text="探测失败：detect-game.ps1 无输出")
            return
        proc = d.get("proc") or "?"
        full = d.get("full")
        txt = "前台：%s | %s | 窗口 %sx%s / 屏幕 %sx%s" % (
            proc, "全屏" if full else "窗口", d.get("w"), d.get("h"), d.get("sw"), d.get("sh"))
        if full:
            ex = wsl("grep -ixc '%s' ~/basalt-src/exempt.txt 2>/dev/null" % proc.lower(), timeout=8)
            if ex.strip().lstrip("0") == "1":
                txt += " → 豁免（不触发）"
            else:
                txt += " → 会触发游戏模式（若不在排除名单）"
        else:
            txt += " → 不触发（非全屏）"
        self.lbl_probe.configure(text=txt + "   |  " + lastlog[:80])

    # ── 扫描本机游戏 ────────────────────────────
    def scan_click(self):
        self.lbl_probe.configure(text="扫描本机游戏库…（Steam/Epic/GOG/Ubisoft/EA）")
        self._spawn(self._scan_worker)

    def _scan_worker(self):
        gs = []
        try:
            if scan_games is not None:
                gs = scan_games.scan_all()
        except Exception:
            gs = []
        self._done(self._show_scan_window, gs)

    def _show_scan_window(self, gs):
        if not gs:
            messagebox.showinfo("扫描", "没扫到游戏（或者 scan_games 模块不可用）")
            return
        win = tk.Toplevel(self)
        win.title("本机游戏（%d）" % len(gs))
        win.geometry("1000x600")
        cols = ("name", "platform", "exe", "dir")
        labels = {"name": "名称", "platform": "平台", "exe": "exe", "dir": "目录"}
        widths = {"name": 260, "platform": 70, "exe": 170, "dir": 460}
        tv = ttk.Treeview(win, columns=cols, show="headings")
        for c in cols:
            tv.heading(c, text=labels[c])
            tv.column(c, width=widths[c], anchor="w")
        vs = ttk.Scrollbar(win, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=vs.set)
        tv.pack(side="top", fill="both", expand=True)
        vs.pack(side="right", fill="y")
        for i, g in enumerate(gs):
            tv.insert("", "end", iid=str(i),
                      values=(g.get("name", ""), g.get("platform", ""),
                              g.get("exe", ""), g.get("dir", "")))
        self.scan_tree = tv
        bf = ttk.Frame(win)
        bf.pack(side="bottom", fill="x", pady=4)
        ttk.Button(bf, text="把选中加入 games.txt",
                   command=lambda: self._scan_add("games.txt")).pack(side="left", padx=4)
        ttk.Button(bf, text="把选中加入 exempt.txt",
                   command=lambda: self._scan_add("exempt.txt")).pack(side="left", padx=4)
        ttk.Button(bf, text="关闭", command=win.destroy).pack(side="right", padx=4)

    def _scan_add(self, which):
        tv = getattr(self, "scan_tree", None)
        if tv is None:
            return
        exes = []
        for iid in tv.selection():
            vals = tv.item(iid).get("values") or []
            if len(vals) >= 3:
                e = str(vals[2]).strip().lower()
                if e.endswith(".exe"):
                    e = e[:-4]
                if e and e not in exes:
                    exes.append(e)
        if not exes:
            messagebox.showinfo("提示", "先在列表里选中行")
            return
        cur = wsl("cat ~/basalt-src/%s 2>/dev/null" % which, timeout=15)
        have = {l.split("#")[0].strip().lower() for l in cur.splitlines() if l.split("#")[0].strip()}
        new = [e for e in exes if e not in have]
        if new:
            alltxt = (cur.rstrip("\n") + "\n" if cur.strip() else "") + "\n".join(new) + "\n"
            wsl("cat > ~/basalt-src/%s" % which, timeout=15, inp=alltxt)
        messagebox.showinfo("已加入", "%s: %s" % (which, ", ".join(new) if new else "（已存在）"))

    def show_log(self):
        self._spawn(self._log_worker)

    def _log_worker(self):
        logs = wsl("tail -40 ~/basalt-game.log 2>/dev/null", timeout=10)
        self._done(self._show_log, logs)

    def _show_log(self, logs):
        win = tk.Toplevel(self)
        win.title("basalt-game.log (tail 40)")
        win.geometry("900x500")
        t = scrolledtext.ScrolledText(win, font=("Consolas", 9))
        t.pack(fill="both", expand=True)
        t.insert("1.0", logs)

    def tick(self):
        self.refresh()
        self.after(5000, self.tick)


if __name__ == "__main__":
    app = App()
    app.mainloop()
