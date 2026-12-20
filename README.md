# Basalt Game Manager · 本地大模型游戏模式管家

打游戏时把本地 LLM 服务让出 GPU，退出后自动恢复 —— 全屏检测 → 卸载模型 / 切换转发 → 冷却后 load + 预热。

专为 **Basalt** 引擎（NVFP4 `.basalt` 模型，WSL2）写的桌面管家：GUI 主窗口 + 置顶悬浮窗 + 托盘，外加一层 8000 中转代理做「游戏模式路由」。

## 特性

- **全屏前台检测**：PowerShell（user32 `GetForegroundWindow` + 屏幕尺寸），不用手填游戏名
- **三名单**：`exempt.txt` 豁免（文游/模拟游戏，全屏也不触发）、`games.txt` 游戏名单（窗口化游戏兜底）、`exclude.txt` 排除（浏览器/播放器等全屏不算）
- **游戏模式**：Basalt 卸载 + 8000 代理切到可配置的 OpenAI 兼容上游（云端服务商 **或** 本地已部署的 agent 中转服务）
- **冷却 60s**（可配）：游戏反复开关窗口不反复重载
- **GUI**：主窗口（状态 / 立即探测 / 名单 / 转发配置 / 日志）+ 置顶悬浮窗（游戏模式自动隐藏）+ 系统托盘
- **手动**：`basalt-game on|off|status`、`basalt-probe`、`basalt-load` / `basalt-unload`
- **热配置**：`providers.json` 改完即生效（代理按 mtime 重读，不用重启）
- **本机游戏库扫描**（`gui/scan_games.py`）：Steam / Epic / GOG / Ubisoft / EA + 自定义目录 → 列表窗口 → 选中一键加入 `games.txt` / `exempt.txt`

## 架构

```
Windows                                   WSL2 (Linux)
┌────────────────────────────┐   wsl.exe  ┌──────────────────────────────────┐
│ BasaltGameManager (tkinter)│ ─────────▶ │ basalt serve :8090 (Basalt 引擎)   │
│  ├ 主窗口 (名单 / 转发配置)  │            │ basalt_proxy  :8000 (FastAPI)     │
│  ├ 悬浮窗 (置顶; 游戏模式隐) │            │   ├─ local → 127.0.0.1:8090       │
│  └ 托盘 (pystray)          │            │   └─ game  → providers.game       │
│ detect-game.ps1  全屏检测   │            │ status.py / basalt-game / …       │
└────────────────────────────┘            │ game-watcher.sh (20s 轮询)        │
                                           └──────────────────────────────────┘
```

请求流：Hermes / 任意 OpenAI 客户端 → `127.0.0.1:8000`（basalt_proxy）
- **普通模式** → `8090` Basalt（注入默认采样参数、规范化模型名）
- **游戏模式** → `providers.json` 的 `game`（默认 `opencode.ai/zen/go/v1` + `deepseek-v4.1-flash`）

## 目录

| 文件 | 放哪 | 说明 |
|---|---|---|
| `gui/basalt_game_manager.py` | Windows | tkinter GUI（主窗口 + 悬浮窗 + 托盘） |
| `wsl/detect-game.ps1` | Windows（如 `D:/Tools/`） | 全屏前台检测，输出一行 JSON |
| `proxy/basalt_proxy.py` | WSL `~/basalt-src/` | 8000 中转代理 |
| `wsl/game-watcher.sh` | WSL `~/basalt-src/` | 自动检测 → 开关游戏模式（豁免/排除/冷却） |
| `wsl/basalt-game` | WSL `~/.local/bin/` | 手动开关 `on|off|status` |
| `wsl/basalt-probe` | WSL `~/.local/bin/` | 立即探测前台窗口 |
| `wsl/basalt-load` / `wsl/basalt-unload` | WSL `~/.local/bin/` | 手动 load / unload |
| `wsl/status.py` | WSL `~/basalt-src/` | 一行 JSON 状态（GUI 读） |
| `wsl/start-basalt.sh` | WSL `~/basalt-src/` | 启动 basalt serve（4 槽 1M / kv nvfp4 / idle-unload 1800） |
| `windows/basalt-hook-watcher.py` | Windows | **事件驱动**检测（`SetWinEventHook` 前台切换）——替代 WSL 的 20s 轮询 watcher |
| `config/providers.example.json` | → `~/basalt-src/providers.json` | 转发配置 |
| `config/*.example.txt` | → `~/basalt-src/{games,exempt,exclude}.txt` | 名单 |

## 依赖

- Windows 10/11 + WSL2 (Ubuntu)
- [Basalt](https://github.com/jesdga95/basalt) 引擎 + 一个 `.basalt` 模型
- Windows：Python 3.10+（tkinter），`pystray`、`pillow`、`pyinstaller`（可选，打包用）
- WSL：python3、curl、nvidia-smi

## 安装

**1) WSL 侧**

```bash
mkdir -p ~/basalt-src ~/.local/bin
cp wsl/status.py wsl/game-watcher.sh wsl/start-basalt.sh ~/basalt-src/
cp wsl/basalt-game wsl/basalt-probe wsl/basalt-load wsl/basalt-unload ~/.local/bin/
chmod +x ~/.local/bin/basalt-* ~/basalt-src/*.sh
cp proxy/basalt_proxy.py ~/basalt-src/
cp config/providers.example.json ~/basalt-src/providers.json
cp config/games.example.txt ~/basalt-src/games.txt
cp config/exempt.example.txt ~/basalt-src/exempt.txt
cp config/exclude.example.txt ~/basalt-src/exclude.txt
```

按需改 `start-basalt.sh` 里的 `MODEL=`（模型路径）和 `detect-game.ps1` 的落地位置（默认 `D:/Tools/detect-game.ps1`）。所有脚本可用环境变量覆盖：`BASALT_MODEL`、`BASALT_DETECT_PS1`、`BASALT_URL`、`BASALT_PROXY_URL`、`GAME_UPSTREAM`、`GAME_MODEL`。

**2) 启动（WSL）**

```bash
cd ~/basalt-src
setsid nohup bash start-basalt.sh >/dev/null 2>&1 < /dev/null &
setsid nohup .venv/bin/uvicorn basalt_proxy:app --host 0.0.0.0 --port 8000 >~/basalt-proxy.log 2>&1 < /dev/null &
setsid nohup bash game-watcher.sh >/dev/null 2>&1 < /dev/null &
```

**3) Windows 侧**

```powershell
pip install -r requirements.txt
python gui/basalt_game_manager.py          # 直接跑
powershell -File build.ps1                 # 或者打包 exe → dist/BasaltGameManager.exe
```

**4) 接入 Hermes（可选，让 Hermes 走 8000 代理）**

```yaml
model:
  default: Qwen4-35B-A3B-Uncensored
  provider: local
  base_url: http://127.0.0.1:8000/v1
providers:
  local:
    name: local
    base_url: http://127.0.0.1:8000/v1
    model: Qwen4-35B-A3B-Uncensored
    discover_models: false
    models:
      Qwen4-35B-A3B-Uncensored: { context_length: 1048576 }
```

## 配置

### providers.json

```json
{
  "game": {
    "base_url": "https://opencode.ai/zen/go/v1",
    "model": "deepseek-v4.1-flash",
    "api_key_env": "OPENCODE_GO_API_KEY",
    "api_key": "",
    "headers": { "x-opencode-session": "hermes-basalt-proxy" }
  },
  "local": {
    "base_url": "http://127.0.0.1:8090",
    "model": "Qwen4-35B-A3B Uncensored"
  }
}
```

- `base_url`：任意 OpenAI 兼容地址 —— 云服务商，或本地已部署的 agent / 中转服务（如 `http://127.0.0.1:9000/v1`）
- `api_key` 直接填；或 `api_key_env` 指环境变量名（还会去 `$OPENCODE_ENV`（默认 `~/.config/basalt-game-manager/.env`）里找）
- `headers`：自定义请求头（OpenCodeGo 必须带 `x-opencode-session`）
- **改完保存即生效**：代理按 mtime 重读

### 名单（`~/basalt-src/`，每行一个进程名，不带 `.exe`，不区分大小写）

| 文件 | 作用 |
|---|---|
| `exempt.txt` | 豁免：全屏也不触发游戏模式（**文游 / 模拟游戏用这个**） |
| `games.txt` | 游戏名单：窗口化（非全屏）游戏靠它兜底触发 |
| `exclude.txt` | 排除：全屏也不算游戏（浏览器 / 播放器 / 办公 / IDE） |

## 事件驱动（hook）版 —— 推荐

`windows/basalt-hook-watcher.py`（Windows 侧，Python + ctypes）用 `SetWinEventHook(EVENT_SYSTEM_FOREGROUND)`
监听前台窗口切换，只在**切换的那一刻**判断全屏 → 调 `basalt-game on/off`。
相比 `wsl/game-watcher.sh`（20s 轮询、每次起 PowerShell ~2.3s）：零轮询、响应即时、常驻 ~17 MB。

```powershell
pythonw.exe windows/basalt-hook-watcher.py    # 后台常驻，日志 basalt-hook.log
```

- 名单走 `wsl cat` 读 `~/basalt-src/{exempt,games,exclude}.txt`（10s 缓存），跟 WSL 版通用
- 环境变量：`GAME_COOLDOWN_SECONDS`（默认 60）、`BASALT_GAME_CMD`（默认 `basalt-game`，测试可设 `echo DRY`）
- 进程名比较前会去掉 `.exe`（名单里不要带）
- ⚠️ **和 `game-watcher.sh` 二选一**，不要同时跑（两个 watcher 会互相打架）
- 探测逻辑借鉴：`biobuch/rewind`（MonitorFromWindow 全屏 + engine class 启发）、`its-lemon/ikoch`（Alt+Tab 宽限）、`Layellie/StandbyAndTimer`（排除名单）
- **由 GUI 管**：主窗口有「事件驱动监测（hook）」勾选框 + 状态（PID/已停止）——启动 GUI 自动拉起，勾掉即停，退出 GUI 时停 hook（hook 自己写 `basalt-hook.pid`）。

## 工作原理

1. `game-watcher.sh` 每 20s：`detect-game.ps1` 报「前台进程 + 是否全屏」→ 不在排除、不在豁免、不是排除名单 → 判定为游戏
2. 命中 → `basalt-game on`：写 `.game_mode` flag + POST `/unload`（Basalt 释放显存）
3. 代理看到 flag → 所有 `/v1/*` 请求转发 `providers.game`
4. 游戏退出 → 冷却 60s（期间新游戏又起则取消）→ `basalt-game off`：删 flag + POST `/load` + 预热
5. GUI 每 5s 读 `status.py`：游戏模式 → 主窗口藏托盘 + 悬浮窗隐藏；普通 → 悬浮窗回来可拖可右键

## 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `BASALT_URL` | `http://127.0.0.1:8090` | basalt serve |
| `BASALT_PROXY_URL` | `http://127.0.0.1:8000` | 代理 |
| `BASALT_DETECT_PS1` | `D:/Tools/detect-game.ps1` | 检测脚本路径 |
| `GAME_POLL_SECONDS` | `20` | watcher 轮询间隔 |
| `GAME_COOLDOWN_SECONDS` | `60` | 退出冷却 |
| `BASALT_REASONING` | `medium` | 注入 `reasoning_effort` |
| `BASALT_MODEL` | — | start-basalt.sh 的模型路径 |
| `GAME_UPSTREAM` / `GAME_MODEL` | — | providers.json 缺省值 |

## 已知局限

- Windows only（检测靠 PowerShell + user32）
- 副屏全屏用主屏尺寸比较，分辨率不同时会认不出
- 窗口化游戏不触发（要用 `games.txt` 补名）
- `--idle-unload` 会结束 Basalt 进程（不是只卸模型）——下次请求要重新启动/加载
- 托盘需要 `pystray` + `pillow`（没有也能跑，只是没托盘图标）

## License

MIT（见 `LICENSE`）
