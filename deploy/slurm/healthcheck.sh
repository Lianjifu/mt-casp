#!/usr/bin/env bash
# Executor 健康检查（EXE-14）。
#
# 检查三件事：进程在不在、状态库能不能写、平台能不能连上。
# 供 systemd 的 ExecStartPost 与外部监控使用。
#
# 退出码：0 健康，1 不健康。

set -euo pipefail

STATE_DB="${MTCASP_EXECUTOR_STATE_DB_PATH:-/var/lib/mtcasp-executor/state.db}"
PLATFORM_URL="${MTCASP_EXECUTOR_PLATFORM_URL:-}"
SERVICE_NAME="mtcasp-executor"

fail() {
    echo "不健康: $1" >&2
    exit 1
}

# 1. 进程在不在
if ! systemctl is-active --quiet "$SERVICE_NAME"; then
    fail "服务未运行"
fi

# 2. 状态库能不能写——写不了就记不住提交，重启后会重复提交
if [[ -n "$STATE_DB" ]]; then
    if ! python3 -c "
import sqlite3, sys
connection = sqlite3.connect('$STATE_DB')
connection.execute('CREATE TABLE IF NOT EXISTS _health_probe (id INTEGER)')
connection.close()
"; then
        fail "状态库不可写: $STATE_DB"
    fi
fi

# 3. 平台能不能连上——连不上说明心跳发不出去，平台会把集群标成 SUSPECT
if [[ -n "$PLATFORM_URL" ]]; then
    if ! curl -fsS --max-time 10 -o /dev/null "$PLATFORM_URL/api/v1/executor/commands"; then
        fail "平台不可达: $PLATFORM_URL"
    fi
fi

echo "健康"
exit 0
