#!/usr/bin/env python3
"""一行 JSON 状态，给 GUI 读。"""
import json
import os
import subprocess
import urllib.request


def get(url, t=2):
    try:
        with urllib.request.urlopen(url, timeout=t) as r:
            return json.loads(r.read())
    except Exception:
        return None


out = {"game_mode": os.path.exists(os.path.expanduser("~/basalt-src/.game_mode"))}

h = get("http://127.0.0.1:8000/health")
out["proxy"] = h.get("mode") if isinstance(h, dict) else None
out["proxy_up"] = h.get("upstream") if isinstance(h, dict) else None

m = get("http://127.0.0.1:8090/v1/models")
try:
    out["basalt"] = m["data"][0]["status"]["value"]
except Exception:
    out["basalt"] = None

try:
    gpu = subprocess.check_output(
        ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader"],
        text=True, timeout=5).strip().splitlines()[0]
    out["gpu"] = gpu.strip()
except Exception:
    out["gpu"] = ""

print(json.dumps(out, ensure_ascii=False))
