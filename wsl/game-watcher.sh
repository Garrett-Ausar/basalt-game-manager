#!/bin/bash
# game-watcher v4 —— 游戏模式自动检测（带冷却）
#   主检测：全屏前台窗口（PowerShell），排除 exclude.txt，豁免 exempt.txt
#   附加：games.txt 名单（可选）
#   命中 → basalt-game on；游戏退出 → 等 COOLDOWN 秒（无新游戏）→ basalt-game off
set -u
BASE="$HOME/basalt-src"
GAMES="${BASALT_GAMES_FILE:-$BASE/games.txt}"
EXEMPT="${BASALT_EXEMPT_FILE:-$BASE/exempt.txt}"
EXCLUDE_FILE="${BASALT_EXCLUDE_FILE:-$BASE/exclude.txt}"
INTERVAL="${GAME_POLL_SECONDS:-20}"
COOLDOWN="${GAME_COOLDOWN_SECONDS:-60}"
LOG="$HOME/basalt-game.log"
STATE_FILE="$BASE/.game_watcher_state"
GAME_CMD="${BASALT_GAME_CMD:-$HOME/.local/bin/basalt-game}"
DETECT_PS1="${BASALT_DETECT_PS1:-D:/Tools/detect-game.ps1}"

DEFAULT_EXCLUDE="chrome msedge firefox brave opera operagx vlc potplayer mpv mpc-hc64 excel word powerpnt outlook zoom teams dingtalk wxwork feishu code idea64 pycharm64 explorer chatgpt hermes wt"

log() { echo "[$(date '+%F %T')] [watcher] $*" >> "$LOG"; }
log "watcher v4 启动 (interval=${INTERVAL}s, cooldown=${COOLDOWN}s, fullscreen+exempt+exclude)"

in_list() {
    [ -f "$2" ] && sed 's/#.*//' "$2" | tr -d ' \r\t' | tr 'A-Z' 'a-z' | grep -v '^$' | grep -qxF "$1"
}
in_exclude() {
    if [ -f "$EXCLUDE_FILE" ]; then
        in_list "$1" "$EXCLUDE_FILE"
    else
        echo " $DEFAULT_EXCLUDE " | grep -qF " $1 "
    fi
}

in_game=0
[ -f "$STATE_FILE" ] && in_game=$(cat "$STATE_FILE" 2>/dev/null || echo 0)
last_ts=$(date +%s)

while true; do
    reason=""

    # 1) 全屏前台（自动）
    js=$(powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$DETECT_PS1" 2>/dev/null | tr -d "\r" | tail -1)
    if [ -n "$js" ]; then
        parsed=$(echo "$js" | python3 -c '
import json,sys
try:
    d=json.load(sys.stdin)
    print("1" if d.get("full") else "0", d.get("proc",""))
except Exception:
    print("0", "")
' 2>/dev/null)
        full=$(echo "$parsed" | cut -d" " -f1)
        proc=$(echo "$parsed" | cut -d" " -f2)
        proc_lc=$(echo "$proc" | tr 'A-Z' 'a-z')
        if [ "$full" = "1" ] && [ -n "$proc_lc" ]; then
            if in_list "$proc_lc" "$EXEMPT"; then
                :
            elif in_exclude "$proc_lc"; then
                :
            else
                reason="fullscreen:$proc"
            fi
        fi
    fi

    # 2) games.txt 名单（可选，豁免优先）
    if [ -z "$reason" ] && [ -f "$GAMES" ]; then
        procs=$(tasklist.exe /fo csv /nh 2>/dev/null | tr -d '"' | cut -d, -f1)
        while IFS= read -r g; do
            g=$(echo "$g" | sed 's/#.*//' | tr -d ' \r\t')
            [ -z "$g" ] && continue
            glc=$(echo "$g" | tr 'A-Z' 'a-z')
            if in_list "$glc" "$EXEMPT"; then continue; fi
            if echo "$procs" | grep -qix "$g"; then reason="list:$g"; break; fi
        done < "$GAMES"
    fi

    now=$(date +%s)
    if [ -n "$reason" ]; then
        last_ts=$now
        if [ "$in_game" = 0 ]; then
            log "检测到游戏（$reason）-> on"
            "$GAME_CMD" on >> "$LOG" 2>&1
            in_game=1; echo 1 > "$STATE_FILE"
        fi
    elif [ "$in_game" = 1 ] && [ $((now - last_ts)) -ge "$COOLDOWN" ]; then
        log "游戏退出 ${COOLDOWN}s 无新游戏 -> off"
        "$GAME_CMD" off >> "$LOG" 2>&1
        in_game=0; echo 0 > "$STATE_FILE"
    fi
    sleep "$INTERVAL"
done
