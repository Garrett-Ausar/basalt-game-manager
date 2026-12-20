#!/bin/bash
# Basalt 启动脚本 —— 4 槽 1M + kv nvfp4 + 30 分钟空闲卸载
#
# --kv nvfp4        4bit KV：ceiling 2,877,952 cells（2.74 个满长 1M）。
#                   代价：MTP 接受率掉到 20–39%（int8 是 63–68%），
#                   且进程内首次请求要 JIT 预热约 100 秒（只此一次）。
# --max-running 4   4 个并发槽位；KV 池共享 elastic，按实际长度分配
# --idle-unload 1800  空闲 30 分钟才卸载（游戏模式会在更早的时候由 basalt-game on 主动卸）
# 不要加 --model-cache-mib（多模型路由专用，单模型会报错）
set -e
cd "$HOME/basalt-src"

MODEL="/mnt/e/AI/Models/Qwen4-35B-A3B-Uncensored-NVFP4-Basalt/Qwen4-35B-A3B-Uncensored-NVFP4.basalt"
LOG="$HOME/basalt-1m.log"

exec ./bin/basalt serve "$MODEL" \
    --host 0.0.0.0 \
    --port 8090 \
    --max-running 4 \
    --kv nvfp4 \
    --ple-io direct \
    --max-context 1048576 \
    --idle-unload 1800 >> "$LOG" 2>&1
