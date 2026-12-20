#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scan-games.py — 扫描本机已安装游戏（Steam / Epic / GOG / Ubisoft / EA / 自定义目录）

用法：
  python scan-games.py                # 表格
  python scan-games.py --json         # JSON
  python scan-games.py --dir D:\\Games # 额外扫自定义目录（每个子文件夹当一个游戏）
"""
import glob
import json
import os
import re
import sys

try:
    import winreg
except ImportError:
    winreg = None

HINTS = (b"d3d11.dll", b"d3d12.dll", b"d3d9.dll", b"vulkan-1.dll", b"opengl32.dll")
BAD = ("unins", "setup", "redist", "crashhandler", "crashreport", "easyanticheat",
       "eac_", "be_", "helper", "updater", "config", "diagnostic", "benchmark",
       "dotnet", "vcredist", "dxsetup")


def _has_gfx(path):
    try:
        with open(path, "rb") as f:
            data = f.read(8 * 1024 * 1024)
        return any(h in data for h in HINTS)
    except Exception:
        return False


def _score_exe(exe_path, game_name):
    fn = os.path.basename(exe_path).lower()
    base = os.path.splitext(fn)[0]
    low = (game_name or "").lower()
    s = 0.0
    for w in BAD:
        if w in fn:
            s -= 6
    try:
        s += min(os.path.getsize(exe_path), 300 * 1024 * 1024) / (100.0 * 1024 * 1024)
    except OSError:
        pass
    if base and (base in low or low in base):
        s += 2
    if _has_gfx(exe_path):
        s += 4
    return s


def pick_exe(game_dir, game_name, max_depth=2):
    """在游戏目录里挑最像主渲染 exe 的（大小 + 名字 + 是否 import 图形 API）"""
    if not game_dir or not os.path.isdir(game_dir):
        return None
    cands = []
    base_len = len(game_dir)
    for root, dirs, files in os.walk(game_dir):
        depth = root[base_len:].count(os.sep)
        if depth > max_depth:
            dirs[:] = []
            continue
        for fn in files:
            if fn.lower().endswith(".exe"):
                cands.append(os.path.join(root, fn))
    if not cands:
        return None
    return max(cands, key=lambda p: _score_exe(p, game_name))


def _reg(sub, name):
    if winreg is None:
        return None
    for r in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(r, sub) as k:
                v, _ = winreg.QueryValueEx(k, name)
                return v
        except Exception:
            continue
    return None


def _add(out, seen, name, platform, gdir, exe_path=None):
    if not gdir or not os.path.isdir(gdir):
        return
    key = os.path.normcase(os.path.abspath(gdir))
    if key in seen:
        return
    seen.add(key)
    if not exe_path or not os.path.exists(exe_path):
        exe_path = pick_exe(gdir, name) or ""
    out.append({
        "name": name or os.path.basename(gdir.rstrip("\\/")),
        "platform": platform,
        "dir": gdir,
        "exe": os.path.basename(exe_path) if exe_path else "",
        "path": exe_path or "",
    })


def scan_steam(out, seen):
    sp = _reg(r"Software\Valve\Steam", "SteamPath")
    if not sp:
        return
    libs = [sp.replace("/", "\\")]
    vdf = os.path.join(libs[0], "steamapps", "libraryfolders.vdf")
    if os.path.exists(vdf):
        try:
            txt = open(vdf, encoding="utf-8", errors="ignore").read()
            for m in re.finditer(r'"path"\s+"([^"]+)"', txt):
                p = m.group(1).replace("\\\\", "\\")
                if p not in libs:
                    libs.append(p)
        except Exception:
            pass
    for lib in libs:
        sa = os.path.join(lib, "steamapps")
        for acf in glob.glob(os.path.join(sa, "appmanifest_*.acf")):
            try:
                t = open(acf, encoding="utf-8", errors="ignore").read()
                di = re.search(r'"installdir"\s+"([^"]*)"', t)
                if not di:
                    continue
                nm = re.search(r'"name"\s+"([^"]*)"', t)
                _add(out, seen, nm.group(1) if nm else di.group(1), "steam",
                     os.path.join(sa, "common", di.group(1)))
            except Exception:
                pass


def scan_epic(out, seen):
    for f in glob.glob(r"C:\ProgramData\Epic\EpicGamesLauncher\Data\Manifests\*.item"):
        try:
            d = json.load(open(f, encoding="utf-8"))
            loc = d.get("InstallLocation") or ""
            exe = d.get("LaunchExecutable") or ""
            p = os.path.join(loc, exe) if exe else ""
            _add(out, seen, d.get("DisplayName") or "?", "epic", loc, p or None)
        except Exception:
            pass


def scan_gog(out, seen):
    if winreg is None:
        return
    for sub in (r"SOFTWARE\WOW6432Node\GOG.com\Games", r"SOFTWARE\GOG.com\Games"):
        try:
            k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, sub)
        except Exception:
            continue
        i = 0
        while True:
            try:
                gid = winreg.EnumKey(k, i)
                i += 1
            except OSError:
                break
            try:
                with winreg.OpenKey(k, gid) as kk:
                    p, _ = winreg.QueryValueEx(kk, "path")
                    try:
                        nm, _ = winreg.QueryValueEx(kk, "gameName")
                    except Exception:
                        nm = gid
                    _add(out, seen, nm, "gog", p)
            except Exception:
                pass


def scan_ubisoft(out, seen):
    if winreg is None:
        return
    try:
        k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                           r"SOFTWARE\WOW6432Node\Ubisoft\Launcher\Installs")
    except Exception:
        return
    i = 0
    while True:
        try:
            gid = winreg.EnumKey(k, i)
            i += 1
        except OSError:
            break
        try:
            with winreg.OpenKey(k, gid) as kk:
                try:
                    p, _ = winreg.QueryValueEx(kk, "InstallDir")
                    _add(out, seen, gid, "ubisoft", p)
                except Exception:
                    pass
        except Exception:
            pass


def scan_ea(out, seen):
    if winreg is None:
        return
    try:
        k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\EA Games")
    except Exception:
        return
    i = 0
    while True:
        try:
            nm = winreg.EnumKey(k, i)
            i += 1
        except OSError:
            break
        try:
            with winreg.OpenKey(k, nm) as kk:
                try:
                    p, _ = winreg.QueryValueEx(kk, "Install Dir")
                    _add(out, seen, nm, "ea", p)
                except Exception:
                    pass
        except Exception:
            pass


def scan_dir(out, seen, root, max_depth=2):
    """自定义目录：每个子文件夹当一个游戏目录"""
    if not os.path.isdir(root):
        return
    for name in sorted(os.listdir(root)):
        d = os.path.join(root, name)
        if os.path.isdir(d):
            _add(out, seen, name, "dir", d, None)


def scan_all(extra_dirs=None):
    out, seen = [], set()
    scan_steam(out, seen)
    scan_epic(out, seen)
    scan_gog(out, seen)
    scan_ubisoft(out, seen)
    scan_ea(out, seen)
    for d in (extra_dirs or []):
        scan_dir(out, seen, d)
    return sorted(out, key=lambda x: (x["name"] or "").lower())


def main():
    dirs = []
    if "--dir" in sys.argv:
        i = sys.argv.index("--dir")
        dirs = sys.argv[i + 1:i + 2]
    gs = scan_all(dirs)
    if "--json" in sys.argv:
        print(json.dumps(gs, ensure_ascii=False, indent=1))
    else:
        for g in gs:
            print("%-42s %-8s %s" % ((g["name"] or "")[:42], g["platform"], g["exe"] or "?"))
        print("-" * 62)
        print("共 %d 个游戏" % len(gs))


if __name__ == "__main__":
    main()
