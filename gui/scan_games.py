#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scan_games.py — 扫描本机已安装游戏（Steam / Epic / GOG / Ubisoft / EA / 厂商注册表 / 自定义目录）

用法：
  python scan_games.py                # 表格
  python scan_games.py --json         # JSON
  python scan_games.py --dir D:\\Games # 额外扫自定义目录（每个子文件夹当一个游戏）

选主 exe 的评分（pick_exe）：大小 + 名字相似度（游戏名 / installdir）
+ exe 的 version info（ProductName / FileDescription）+ 是否 import 图形 DLL − 坏词。
"""
import difflib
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
       "dotnet", "vcredist", "dxsetup",
       "crs-", "dxwnd", "uploader", "handler", "crash", "report",
       "installer", "install", "launcher")

# ── exe 的 version info（Windows 文件属性 → ProductName / FileDescription）──
try:
    import ctypes
    from ctypes import wintypes as _wt

    _ver = ctypes.WinDLL("version")
    _ver.GetFileVersionInfoSizeW.argtypes = [_wt.LPCWSTR, ctypes.POINTER(_wt.DWORD)]
    _ver.GetFileVersionInfoSizeW.restype = _wt.DWORD
    _ver.GetFileVersionInfoW.argtypes = [_wt.LPCWSTR, _wt.DWORD, _wt.DWORD, ctypes.c_void_p]
    _ver.GetFileVersionInfoW.restype = _wt.BOOL
    _ver.VerQueryValueW.argtypes = [ctypes.c_void_p, _wt.LPCWSTR,
                                    ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_uint)]
    _ver.VerQueryValueW.restype = _wt.BOOL
except Exception:
    _ver = None


def _version_strings(path):
    if not _ver:
        return {}
    try:
        sz = _ver.GetFileVersionInfoSizeW(path, None)
        if not sz:
            return {}
        buf = ctypes.create_string_buffer(sz)
        if not _ver.GetFileVersionInfoW(path, 0, sz, buf):
            return {}
        lp = ctypes.c_void_p()
        ln = ctypes.c_uint()
        out = {}
        if _ver.VerQueryValueW(buf, r"\VarFileInfo\Translation",
                               ctypes.byref(lp), ctypes.byref(ln)) and ln.value >= 4:
            a = ctypes.cast(lp, ctypes.POINTER(ctypes.c_ushort))
            code = "%04x%04x" % (a[0], a[1])
            for k in ("ProductName", "FileDescription"):
                if _ver.VerQueryValueW(buf, "\\StringFileInfo\\%s\\%s" % (code, k),
                                       ctypes.byref(lp), ctypes.byref(ln)):
                    out[k] = ctypes.wstring_at(lp) or ""
        return out
    except Exception:
        return {}


def _clean(s):
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


def _name_sim(a, b):
    ca, cb = _clean(a), _clean(b)
    if not ca or not cb:
        return 0.0
    if ca == cb:
        return 1.0
    if ca in cb or cb in ca:
        return 0.2 + 0.8 * min(len(ca), len(cb)) / float(max(len(ca), len(cb)))
    return difflib.SequenceMatcher(None, ca, cb).ratio()


def _has_gfx(path):
    try:
        with open(path, "rb") as f:
            data = f.read(8 * 1024 * 1024)
        return any(h in data for h in HINTS)
    except Exception:
        return False


def _score_exe(exe_path, names):
    fn = os.path.basename(exe_path).lower()
    base = os.path.splitext(fn)[0]
    s = 0.0
    for w in BAD:
        if w in fn:
            s -= 6
    try:
        s += min(os.path.getsize(exe_path), 300 * 1024 * 1024) / (100.0 * 1024 * 1024)
    except OSError:
        pass
    s += 6.0 * max([_name_sim(base, n) for n in names] + [0.0])
    vi = _version_strings(exe_path)
    for k in ("ProductName", "FileDescription"):
        v = vi.get(k) or ""
        if v:
            s += 6.0 * max([_name_sim(v, n) for n in names] + [0.0])
            lv = v.lower()
            if any(w in lv for w in ("crash", "handler", "uploader", "report")):
                s -= 6
    if _has_gfx(exe_path):
        s += 3
    return s


def pick_exe(game_dir, game_name, alts=None, max_depth=3):
    """在游戏目录里挑最像主渲染 exe 的。
    alts: 额外候选名（如 Steam 的 installdir，PAL3A 这类对不上正式名的）"""
    if not game_dir or not os.path.isdir(game_dir):
        return None
    names = [game_name or ""] + [a for a in (alts or []) if a]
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

    def _cheap(p):
        fn = os.path.basename(p).lower()
        s = 0.0
        for w in BAD:
            if w in fn:
                s -= 6
        try:
            s += min(os.path.getsize(p), 300 * 1024 * 1024) / (100.0 * 1024 * 1024)
        except OSError:
            pass
        s += 6.0 * max([_name_sim(os.path.splitext(fn)[0], n) for n in names] + [0.0])
        return s

    if len(cands) > 8:            # 便宜预筛：只对前 8 个做 version info / gfx 检查（8MB 读盘）
        cands = sorted(cands, key=_cheap, reverse=True)[:8]
    return max(cands, key=lambda p: _score_exe(p, names))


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


def _add(out, seen, name, platform, gdir, exe_path=None, alts=None):
    if not gdir or not os.path.isdir(gdir):
        return
    key = os.path.normcase(os.path.abspath(gdir))
    if key in seen:
        return
    seen.add(key)
    if not exe_path or not os.path.exists(exe_path):
        exe_path = pick_exe(gdir, name, alts) or ""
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
                label = nm.group(1) if nm else di.group(1)
                if "redistributable" in label.lower() or label.lower().startswith("steamworks"):
                    continue
                _add(out, seen, label, "steam",
                     os.path.join(sa, "common", di.group(1)), None, [di.group(1)])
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


VENDOR_JUNK = ("viewer", "setup", "install", "update", "service", "agent",
               "launcher", "download", "battle.net", "hoyoplay")


def _walk_vendor(out, seen, platform, root, sub, depth, label):
    """枚举注册表键的值：任何字符串若指向存在的目录 → 当游戏目录"""
    if any(w in (label or "").lower() for w in VENDOR_JUNK):
        return
    try:
        k = winreg.OpenKey(root, sub)
    except Exception:
        return
    try:
        i = 0
        while True:
            try:
                nm, val, _t = winreg.EnumValue(k, i)
                i += 1
            except OSError:
                break
            if isinstance(val, str) and val and os.path.isdir(val):
                _add(out, seen, label, platform, val)
    except Exception:
        pass
    if depth <= 0:
        return
    i = 0
    while True:
        try:
            sk = winreg.EnumKey(k, i)
            i += 1
        except OSError:
            break
        _walk_vendor(out, seen, platform, root, sub + "\\" + sk, depth - 1, sk)
    try:
        winreg.CloseKey(k)
    except Exception:
        pass


def scan_vendors(out, seen):
    """MMO / 二游 常见厂商的注册表（best-effort）：
    Blizzard(Battle.net)、miHoYo(Cognosphere / HoYoPlay)、网易、金山/西山居(剑网3)、SquareEnix(FF14)"""
    if winreg is None:
        return
    vendors = [
        ("blizzard", [r"SOFTWARE\WOW6432Node\Blizzard Entertainment", r"SOFTWARE\Blizzard Entertainment"]),
        ("mihoyo", [r"Software\miHoYo"]),
        ("cognosphere", [r"Software\Cognosphere"]),
        ("hoyoplay", [r"Software\HoYoPlay", r"Software\HoYoverse"]),
        ("netease", [r"SOFTWARE\WOW6432Node\Netease", r"Software\Netease"]),
        ("kingsoft", [r"SOFTWARE\Kingsoft", r"SOFTWARE\WOW6432Node\kingsoft"]),
        ("squareenix", [r"SOFTWARE\SquareEnix", r"SOFTWARE\WOW6432Node\SquareEnix"]),
    ]
    for platform, subs in vendors:
        for sub in subs:
            for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                _walk_vendor(out, seen, platform, root, sub, 2, sub.split("\\")[-1])


# ── Uninstall 注册表：已知游戏名关键词 → InstallLocation / DisplayIcon / UninstallString ──
GAME_HINTS = ("wuthering waves", "鸣潮", "endfield", "终末地", "arknights", "明日方舟",
              "jx3", "剑网", "剑侠情缘",
              "final fantasy xiv", "ffxiv", "最终幻想",
              "燕云", "where winds meet",
              "genshin", "原神", "star rail", "星穹", "zenless", "绝区零",
              "逆水寒", "永劫无间", "naraka", "world of warcraft", "魔兽",
              "overwatch", "守望", "dota", "valorant", "无畏契约",
              "league of legends", "英雄联盟",
              "少女前线", "尘白", "战双", "碧蓝", "无限暖暖", "恋与深空")
JUNK_NAME_WORDS = ("助手", "工具", "helper", "tool", "启动器", "launcher", "加速器", "修改器", "mod")

_UNINSTALL_ROOTS = [
    (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
    (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
] if winreg else []


def _path_from_str(s):
    """从 InstallLocation / DisplayIcon / UninstallString 抽出存在的目录"""
    if not s:
        return ""
    s = str(s).strip().strip('"')
    if "," in s and not os.path.isdir(s):
        s = s.split(",")[0].strip().strip('"')
    if s.lower().endswith(".exe"):
        s = os.path.dirname(s)
    return s if s and os.path.isdir(s) else ""


def scan_uninstall_games(out, seen):
    """Uninstall 注册表里 DisplayName 命中已知游戏关键词 → 从三个字段里找安装目录"""
    if winreg is None:
        return
    for root, base in _UNINSTALL_ROOTS:
        try:
            k = winreg.OpenKey(root, base)
        except Exception:
            continue
        i = 0
        while True:
            try:
                sk = winreg.EnumKey(k, i)
                i += 1
            except OSError:
                break
            try:
                with winreg.OpenKey(k, sk) as kk:
                    def q(n):
                        try:
                            return winreg.QueryValueEx(kk, n)[0]
                        except Exception:
                            return ""
                    nm = q("DisplayName") or ""
                    low = nm.lower()
                    if not any(h in low for h in GAME_HINTS):
                        continue
                    if any(w in low for w in JUNK_NAME_WORDS):
                        continue
                    d = (_path_from_str(q("InstallLocation"))
                         or _path_from_str(q("DisplayIcon"))
                         or _path_from_str(q("UninstallString")))
                    if d:
                        _add(out, seen, nm, "uninstall", d)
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
    scan_vendors(out, seen)
    scan_uninstall_games(out, seen)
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
