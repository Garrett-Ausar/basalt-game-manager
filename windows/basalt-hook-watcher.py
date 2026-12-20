#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
basalt-hook-watcher — Windows 侧事件驱动游戏检测（SetWinEventHook + 0.5s 复核）

  游戏判定（借鉴开源实现：biobuch/rewind、its-lemon/ikoch、Layellie/StandbyAndTimer）：
    - 全屏：窗口矩形覆盖「它所在显示器」的 95%+（MonitorFromWindow，不是主屏尺寸）
    - 过滤：IsWindowVisible / IsIconic / DWM cloaked / shell 类（Progman、WorkerW…）
    - 名单：exempt.txt（豁免）/ exclude.txt（排除）/ games.txt（手动）
    - 引擎类启发：UnrealWindow / UnityWndClass / SDL_app / GLFW30 / CryENGINE … 算游戏
    - alt-tab 宽限：上一个游戏进程还活着就保持；进程没了才冷却（COOLDOWN 秒）后 off
    - 两次连续确认不需要：worker 0.5s 复核 + COOLDOWN 已防抖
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
NO_WINDOW = 0x08000000

DEFAULT_EXCLUDE = (
    "chrome msedge firefox brave opera operagx vivaldi vlc potplayer potplayermini "
    "potplayermini64 mpv mpc-hc64 mpc-be mpc-be64 wmplayer video.ui "
    "excel word powerpnt outlook zoom teams ms-teams dingtalk wxwork feishu "
    "code idea64 pycharm64 explorer chatgpt hermes wt nvidia app "
    "dwm logonui lockapp shellexperiencehost searchhost applicationframehost "
    "winlogon csrss snippingtool screenclippinghost mstsc msrdc discord obs64 obs32 "
    "photos claude"
).split()

SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}
ENGINE_CLASSES = {"UnrealWindow", "UnityWndClass", "RiotWindowClass", "Valve001",
                  "SDL_app", "GLFW30", "CryENGINE", "LWJGL", "WINDOWSCLIENT"}

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
try:
    dwmapi = ctypes.WinDLL("dwmapi")
except OSError:
    dwmapi = None


class RECT(ctypes.Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", RECT),
                ("rcWork", RECT), ("dwFlags", wintypes.DWORD)]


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


def get_class(hwnd):
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def is_cloaked(hwnd):
    """DWM cloaked 窗口（UWP 后台 / 虚拟桌面）不算"""
    if not dwmapi:
        return False
    v = wintypes.DWORD(0)
    try:
        r = dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), 14,   # DWMWA_CLOAKED
                                         ctypes.byref(v), ctypes.sizeof(v))
        return r == 0 and v.value != 0
    except Exception:
        return False


def is_fullscreen(hwnd):
    """窗口矩形覆盖「它所在显示器」的 95%+"""
    r = RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return False
    w = r.right - r.left
    h = r.bottom - r.top
    mon = user32.MonitorFromWindow(hwnd, 2)   # MONITOR_DEFAULTTONEAREST
    if not mon:
        return False
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    if not user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
        return False
    mw = mi.rcMonitor.right - mi.rcMonitor.left
    mh = mi.rcMonitor.bottom - mi.rcMonitor.top
    return mw > 0 and mh > 0 and w >= mw * 0.95 and h >= mh * 0.95


def probe_state():
    """(proc, fullscreen, class, pid) —— 前台窗口实时状态；非普通窗口返回空"""
    h = user32.GetForegroundWindow()
    if not h:
        return "", False, "", 0
    if not user32.IsWindowVisible(h) or user32.IsIconic(h):
        return "", False, "", 0
    if is_cloaked(h):
        return "", False, "", 0
    cls = get_class(h)
    if cls in SHELL_CLASSES:
        return "", False, "", 0
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
    return get_proc_name(h), is_fullscreen(h), cls, pid.value


def pid_alive(pid):
    if not pid:
        return False
    h = kernel32.OpenProcess(0x1000, False, pid)
    if not h:
        return False
    try:
        code = wintypes.DWORD()
        if kernel32.GetExitCodeProcess(h, ctypes.byref(code)):
            return code.value == 259   # STILL_ACTIVE
        return False
    finally:
        kernel32.CloseHandle(h)


def wsl_cat(name):
    """读 WSL 里的 ~/basalt-src/<name>（UNC 在 Python 里 isdir 不认，走 wsl cat）。"""
    try:
        out = subprocess.run(WSL + ["cat ~/basalt-src/%s 2>/dev/null" % name],
                             capture_output=True, text=True, timeout=10,
                             encoding="utf-8", errors="replace",
                             creationflags=NO_WINDOW)   # 别让 wsl.exe 弹 shell 窗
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
                       creationflags=NO_WINDOW)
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
    log("hook watcher 启动 (cooldown=%ss, monitor+grace+engine)" % COOLDOWN)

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

    wake = threading.Event()

    def on_event(hook, event, hwnd, id_object, id_child, thread, ms):
        wake.set()

    cb = WinEventProc(on_event)
    # EVENT_SYSTEM_FOREGROUND=3, WINEVENT_OUTOFCONTEXT|WINEVENT_SKIPOWNPROCESS
    hook = user32.SetWinEventHook(3, 3, None, cb, 0, 0, 0x0000 | 0x0002)
    if not hook:
        log("SetWinEventHook 失败")
        return

    def worker():
        in_game = False
        last_true = time.time()
        last_game_pid = 0
        last_beat = 0.0
        while True:
            wake.wait(0.5)      # 事件唤醒 or 0.5s 复核（Alt+Enter 全屏化不触发前台切换）
            wake.clear()
            now = time.time()
            if now - last_beat >= 5:    # pidfile 心跳：mtime 新鲜 = 我还活着（防 PID 复用误判）
                last_beat = now
                try:
                    os.utime(pidfile_path(), None)
                except Exception:
                    pass
            load_names()
            proc, full, cls, pid = probe_state()
            p = norm(proc)
            want = False
            reason = ""
            if p and p in names["exempt"]:
                pass
            elif p and p in names["exclude"]:
                pass
            elif p and full:
                want = True
                reason = "fullscreen:" + proc
            elif p and p in names["games"]:
                want = True
                reason = "list:" + proc
            elif cls in ENGINE_CLASSES:
                want = True
                reason = "engine:" + cls

            if want:
                last_true = time.time()
                if pid:
                    last_game_pid = pid
                if not in_game:
                    log("检测到游戏（%s）-> on" % reason)
                    run_cmd(GAME_CMD + " on")
                    in_game = True
            elif in_game:
                # alt-tab 宽限：上一个游戏进程还活着 → 保持
                if last_game_pid and pid_alive(last_game_pid):
                    last_true = time.time()
                elif time.time() - last_true >= COOLDOWN:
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
