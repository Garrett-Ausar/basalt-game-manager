#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
basalt-hook-watcher — Windows 侧事件驱动游戏检测
  用 SetWinEventHook(EVENT_SYSTEM_FOREGROUND) 监听前台窗口切换 → 判断是否全屏 →
  调 `basalt-game on/off`（走 wsl.exe）。替代 WSL 里每 20 秒的 game-watcher.sh。

  为什么不轮询：不调 PowerShell（每次 ~2.3s 启动），只有切窗口那一刻才做判定。
  名单读 WSL 的 ~/basalt-src/{exempt,games,exclude}.txt（UNC 路径 \\wsl.localhost\...）。
"""
import ctypes
import os
import subprocess
import threading
import time
from ctypes import wintypes

LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "basalt-hook.log")
COOLDOWN = int(os.environ.get("GAME_COOLDOWN_SECONDS", "60"))
WSL = ["wsl.exe", "-e", "bash", "-lc"]
GAME_CMD = os.environ.get("BASALT_GAME_CMD", "basalt-game")
DEFAULT_EXCLUDE = ("chrome msedge firefox brave opera operagx vlc potplayer mpv mpc-hc64 "
                   "excel word powerpnt outlook zoom teams dingtalk wxwork feishu "
                   "code idea64 pycharm64 explorer chatgpt hermes wt nvidia app").split()

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


class RECT(ctypes.Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


WinEventProc = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND,
                                  wintypes.LONG, wintypes.LONG, wintypes.DWORD, wintypes.DWORD)


def log(msg):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


def get_proc_name(hwnd):
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return ""
    h = kernel32.OpenProcess(0x1000, False, pid.value)   # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value)
        return ""
    finally:
        kernel32.CloseHandle(h)


def is_fullscreen(hwnd):
    r = RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return False
    w = r.right - r.left
    h = r.bottom - r.top
    return w >= int(user32.GetSystemMetrics(0) * 0.95) and h >= int(user32.GetSystemMetrics(1) * 0.95)


def wsl_cat(name):
    """读 WSL 里的 ~/basalt-src/<name>（UNC 在 Python 里 isdir 不认，走 wsl cat）。"""
    try:
        out = subprocess.run(WSL + ["cat ~/basalt-src/%s 2>/dev/null" % name],
                             capture_output=True, text=True, timeout=10,
                             encoding="utf-8", errors="replace",
                             creationflags=0x08000000)   # CREATE_NO_WINDOW：不让 wsl.exe 弹 shell 窗
        return out.stdout
    except Exception:
        return ""


def parse_names(text):
    return {ln.split("#")[0].strip().lower() for ln in text.splitlines() if ln.split("#")[0].strip()}


def norm(p):
    """'Chrome.exe' -> 'chrome'（名单里都不带 .exe）"""
    p = (p or "").lower()
    return p[:-4] if p.endswith(".exe") else p


def run_cmd(cmd):
    try:
        subprocess.run(WSL + [cmd], capture_output=True, timeout=480,
                       creationflags=0x08000000)   # 同样：别弹 shell 窗
    except Exception as e:
        log("run_cmd %r failed: %r" % (cmd, e))


def pidfile_path():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "basalt-hook.pid")


def main():
    try:
        with open(pidfile_path(), "w") as f:
            f.write(str(os.getpid()))
    except Exception:
        pass
    log("hook watcher 启动 (cooldown=%ss)" % COOLDOWN)

    state = {"proc": "", "full": False}
    names = {"t": 0.0, "exempt": set(), "exclude": set(DEFAULT_EXCLUDE), "games": set()}

    def load_names():
        now = time.time()
        if now - names["t"] < 10:
            return
        names["t"] = now
        names["exempt"] = parse_names(wsl_cat("exempt.txt"))
        ex = parse_names(wsl_cat("exclude.txt"))
        names["exclude"] = ex or set(DEFAULT_EXCLUDE)
        names["games"] = parse_names(wsl_cat("games.txt"))

    def on_event(hook, event, hwnd, id_object, id_child, thread, ms):
        try:
            h = user32.GetForegroundWindow()
            state["proc"] = get_proc_name(h)
            state["full"] = is_fullscreen(h)
        except Exception:
            pass

    cb = WinEventProc(on_event)
    # EVENT_SYSTEM_FOREGROUND=3, WINEVENT_OUTOFCONTEXT|WINEVENT_SKIPOWNPROCESS
    hook = user32.SetWinEventHook(3, 3, None, cb, 0, 0, 0x0000 | 0x0002)
    if not hook:
        log("SetWinEventHook 失败")
        return

    # 初始状态
    h0 = user32.GetForegroundWindow()
    state["proc"] = get_proc_name(h0)
    state["full"] = is_fullscreen(h0)

    def worker():
        in_game = False
        last_true = time.time()
        while True:
            time.sleep(0.5)
            load_names()
            p = norm(state["proc"])
            want = False
            reason = ""
            if p:
                if p in names["exempt"]:
                    pass
                elif state["full"] and p not in names["exclude"]:
                    want = True
                    reason = "fullscreen:" + p
                elif p in names["games"]:
                    want = True
                    reason = "list:" + p
            now = time.time()
            if want:
                last_true = now
                if not in_game:
                    log("检测到游戏（%s）-> on" % reason)
                    run_cmd(GAME_CMD + " on")
                    in_game = True
            elif in_game and now - last_true >= COOLDOWN:
                log("游戏退出 -> off")
                run_cmd(GAME_CMD + " off")
                in_game = False

    threading.Thread(target=worker, daemon=True).start()

    msg = wintypes.MSG()
    try:
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
    finally:
        try:
            os.remove(pidfile_path())
        except Exception:
            pass


if __name__ == "__main__":
    main()
