"""
Basalt 中转代理：8000
  普通模式  → local provider（默认 http://127.0.0.1:8090，Basalt）
  游戏模式  → game provider（默认 OpenCodeGo / deepseek-v4.1-flash）

转发目标 / 模型 / 密钥 读 ~/basalt-src/providers.json（mtime 变了自动重读，不用重启）：
{
  "game":  {"base_url": "https://opencode.ai/zen/go/v1", "model": "deepseek-v4.1-flash",
            "api_key_env": "OPENCODE_GO_API_KEY", "api_key": "", "headers": {...}},
  "local": {"base_url": "http://127.0.0.1:8090", "model": "Qwen4-35B-A3B Uncensored"}
}
api_key 直接填，或 api_key_env 指环境变量名（也去 Hermes 的 .env 里找）。
游戏模式开关 = $HOME/basalt-src/.game_mode 是否存在。
"""
import json
import os
from pathlib import Path

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse

UPSTREAM = os.environ.get("BASALT_UPSTREAM", "http://127.0.0.1:8090")
GAME_UPSTREAM = os.environ.get("GAME_UPSTREAM", "https://opencode.ai/zen/go/v1")
GAME_MODEL = os.environ.get("GAME_MODEL", "deepseek-v4.1-flash")
GAME_FLAG = Path(os.environ.get("BASALT_GAME_FLAG", os.path.expanduser("~/basalt-src/.game_mode")))
ENV_FILE = os.environ.get("OPENCODE_ENV", os.path.expanduser("~/.config/basalt-game-manager/.env"))
OPENCODE_SESSION = os.environ.get("OPENCODE_SESSION_ID", "hermes-basalt-proxy")
PROVIDERS_FILE = Path(os.environ.get("BASALT_PROVIDERS_FILE", os.path.expanduser("~/basalt-src/providers.json")))

# ── 注入的默认参数（仅普通模式；按需改这里）──────────────────
INJECT = {
    "temperature": 0.95,
    "top_p": 0.95,
    "top_k": 20,
}
INJECT_REASONING = os.environ.get("BASALT_REASONING", "medium")
INJECT_SYSTEM = os.environ.get("BASALT_SYSTEM", "")

CANONICAL_MODEL = "Qwen4-35B-A3B Uncensored"

HOP_HEADERS = {"host", "content-length", "connection", "accept-encoding",
               "transfer-encoding", "keep-alive"}

app = FastAPI(title="basalt-proxy", docs_url=None, redoc_url=None)

_prov_cache = {"mtime": None, "data": {}}


def _load_providers() -> dict:
    try:
        st = PROVIDERS_FILE.stat()
        if _prov_cache["mtime"] == st.st_mtime:
            return _prov_cache["data"]
        data = json.loads(PROVIDERS_FILE.read_text(encoding="utf-8"))
        _prov_cache["mtime"] = st.st_mtime
        _prov_cache["data"] = data if isinstance(data, dict) else {}
        return _prov_cache["data"]
    except Exception:
        return _prov_cache["data"] or {}


def _env_lookup(name: str) -> str:
    v = os.environ.get(name, "").strip()
    if v:
        return v
    try:
        for line in Path(ENV_FILE).read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith(name + "="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    except Exception:
        pass
    return ""


def _provider(game: bool) -> dict:
    cfg = _load_providers()
    if game:
        d = cfg.get("game") or {}
        base = (d.get("base_url") or GAME_UPSTREAM).rstrip("/")
        model = d.get("model") or GAME_MODEL
        api = (d.get("api_key") or "").strip() or _env_lookup(d.get("api_key_env") or "OPENCODE_GO_API_KEY")
        hdrs = d.get("headers") if isinstance(d.get("headers"), dict) else {}
        if not hdrs and "opencode.ai" in base:
            hdrs = {"x-opencode-session": OPENCODE_SESSION}
        return {"base_url": base, "model": model, "api_key": api, "headers": hdrs}
    d = cfg.get("local") or {}
    base = (d.get("base_url") or UPSTREAM).rstrip("/")
    model = d.get("model") or CANONICAL_MODEL
    return {"base_url": base, "model": model, "api_key": "", "headers": {}}


def _game_mode() -> bool:
    return GAME_FLAG.exists()


def _mutate(payload: dict, model: str) -> dict:
    if not isinstance(payload, dict):
        return payload
    if payload.get("model") and payload["model"] != model:
        payload["model"] = model
    for k, v in INJECT.items():
        payload.setdefault(k, v)
    if INJECT_REASONING and "reasoning_effort" not in payload:
        payload["reasoning_effort"] = INJECT_REASONING
    if INJECT_SYSTEM:
        msgs = payload.get("messages")
        if isinstance(msgs, list) and (not msgs or msgs[0].get("role") != "system"):
            payload["messages"] = [{"role": "system", "content": INJECT_SYSTEM}] + msgs
    return payload


def _join(base: str, path: str) -> str:
    b = base.rstrip("/")
    if b.endswith("/v1"):
        return f"{b}/{path}"
    return f"{b}/v1/{path}"


@app.api_route("/v1/{path:path}", methods=["GET", "POST", "DELETE"])
async def proxy(path: str, request: Request):
    raw = await request.body()
    game = _game_mode()
    p = _provider(game)
    headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP_HEADERS}

    if game:
        if p["api_key"]:
            headers["authorization"] = f"Bearer {p['api_key']}"
        for k, v in p["headers"].items():
            headers[k] = v
        if request.method == "POST" and raw:
            try:
                payload = json.loads(raw)
                if isinstance(payload, dict):
                    payload["model"] = p["model"]
                    raw = json.dumps(payload, ensure_ascii=False).encode()
            except Exception:
                pass
    else:
        if request.method == "POST" and raw:
            try:
                payload = json.loads(raw)
                if isinstance(payload, dict):
                    raw = json.dumps(_mutate(payload, p["model"]), ensure_ascii=False).encode()
            except Exception:
                pass

    url = _join(p["base_url"], path)
    client = httpx.AsyncClient(timeout=httpx.Timeout(None, connect=15.0))
    req = client.build_request(request.method, url, content=raw or None, headers=headers)
    resp = await client.send(req, stream=True)

    # 保留 content-encoding：body 是 aiter_raw 原样透传的（gzip 的就得带 gzip 头）
    out_headers = {k: v for k, v in resp.headers.items()
                   if k.lower() not in HOP_HEADERS}

    async def body():
        try:
            async for chunk in resp.aiter_raw():
                yield chunk
        finally:
            await resp.aclose()
            await client.aclose()

    return StreamingResponse(body(), status_code=resp.status_code, headers=out_headers,
                             media_type=resp.headers.get("content-type"))


@app.get("/health")
async def health():
    game = _game_mode()
    p = _provider(game)
    async with httpx.AsyncClient(timeout=10) as c:
        try:
            r = await c.get(_join(p["base_url"], "models"))
            return {"proxy": "ok", "mode": "game" if game else "basalt",
                    "upstream": r.status_code}
        except Exception as e:  # noqa: BLE001
            return {"proxy": "ok", "mode": "game" if game else "basalt",
                    "upstream": f"error: {type(e).__name__}"}


@app.get("/proxy/mode")
async def mode_info():
    game = _game_mode()
    p = _provider(game)
    return {"game_mode": game, "upstream": p["base_url"], "model": p["model"]}
