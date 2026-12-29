#!/usr/bin/env bash
# 本地全链路环境。
#
# **一条命令起完整条链路**——平台四个进程 + 前端 + 用假 Slurm 驱动的 Executor，
# 任务能从提交一路跑到 SUCCEEDED，不用真集群。
#
# 用法：
#   ./deploy/dev/local-stack.sh up      # 起全栈
#   ./deploy/dev/local-stack.sh down    # 停全栈
#   ./deploy/dev/local-stack.sh status  # 看状态
#
# 端口默认后端 8020、前端 5180，可用环境变量覆盖。

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RUN_DIR="${MTCASP_DEV_RUN_DIR:-/tmp/mtcasp-dev}"
LOG_DIR="$RUN_DIR/logs"
PID_DIR="$RUN_DIR/pids"

API_PORT="${API_PORT:-8020}"
FRONTEND_PORT="${FRONTEND_PORT:-5180}"
DB_HOST="${DB_HOST:-localhost}"
DB_PORT="${DB_PORT:-5433}"
DB_NAME="${DB_NAME:-mtcasp}"
DB_USER="${DB_USER:-mtcasp}"
DB_PASSWORD="${DB_PASSWORD:-mtcasp}"
ADMIN_EMAIL="${ADMIN_EMAIL:-admin@example.com}"
ADMIN_PASSWORD="${ADMIN_PASSWORD:-ChangeMe123!}"
#: 另两个登录入口的账号——登录页按身份分了入口，
#: 每个入口都得有账号能登进去
TENANT_ADMIN_EMAIL="${TENANT_ADMIN_EMAIL:-tenant-admin@example.com}"
TENANT_OPERATOR_EMAIL="${TENANT_OPERATOR_EMAIL:-tenant-operator@example.com}"

WORKSPACE_ROOT="${WORKSPACE_ROOT:-$RUN_DIR/workspace}"
STATE_DB_PATH="${STATE_DB_PATH:-$RUN_DIR/executor-state/state.db}"
#: 求解器路径——**要跟 seed 的 --solver-path 一致**，
#: 模板的 entry_arguments 写的就是它
SOLVER_PATH="${SOLVER_PATH:-/tmp/mtcasp-dev/solver/demo-solver.sh}"
FAKE_SLURM_BIN="$RUN_DIR/fake-slurm/bin"
FAKE_SLURM_STATE="${FAKE_SLURM_STATE:-$RUN_DIR/fake-slurm/state}"

PYTHON="${PYTHON:-$REPO_ROOT/backend/.venv/bin/python}"

log() { printf '\033[36m[dev]\033[0m %s\n' "$*"; }
err() { printf '\033[31m[dev]\033[0m %s\n' "$*" >&2; }
warn() { printf '\033[33m[dev]\033[0m %s\n' "$*" >&2; }

# ---- 进程管理 ----

pid_of() {
  local name="$1"
  local file="$PID_DIR/$name.pid"
  [[ -f "$file" ]] && cat "$file" || true
}

is_running() {
  local pid
  pid="$(pid_of "$1")"
  [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null
}

start_process() {
  local name="$1"
  shift
  if is_running "$name"; then
    log "$name 已在运行（PID $(pid_of "$name")）"
    return
  fi
  mkdir -p "$LOG_DIR" "$PID_DIR"
  # **三个流全部重定向**——后台进程仍持有本脚本的 stdout 管道时，
  # 调用方会一直等脚本退出
  ( exec "$@" ) >"$LOG_DIR/$name.log" 2>&1 < /dev/null &
  echo $! >"$PID_DIR/$name.pid"
  log "$name 已启动（PID $(pid_of "$name")），日志 $LOG_DIR/$name.log"
}

stop_process() {
  local name="$1"
  local pid
  pid="$(pid_of "$name")"
  if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
    kill "$pid" 2>/dev/null || true
    for _ in $(seq 1 20); do
      kill -0 "$pid" 2>/dev/null || break
      sleep 0.2
    done
    kill -9 "$pid" 2>/dev/null || true
    log "$name 已停止"
  fi
  rm -f "$PID_DIR/$name.pid"
}

# ---- 准备 ----

prepare_dirs() {
  mkdir -p "$RUN_DIR" "$LOG_DIR" "$PID_DIR" "$WORKSPACE_ROOT" \
           "$FAKE_SLURM_BIN" "$FAKE_SLURM_STATE" \
           "$(dirname "$STATE_DB_PATH")"
}

# 假 Slurm：每个命令写一个包装脚本。
#
# **不用软链**——软链指向的 .py 没有执行权限，也未必有 shebang。
# 包装脚本顺带把命令名作为第一个参数传进去，假 Slurm 据此分发。
prepare_fake_slurm() {
  local module="$REPO_ROOT/backend/src/mtcasp/cluster_executor/testing/fake_slurm_cli.py"
  [[ -f "$module" ]] || { err "找不到假 Slurm 模块：$module"; return 1; }
  for command in sbatch squeue sacct scancel sinfo module; do
    # **先删旧的**——上一轮留下的软链会让 cat 穿透写坏目标文件
    rm -f "$FAKE_SLURM_BIN/$command"
    cat > "$FAKE_SLURM_BIN/$command" <<WRAPPER
#!/bin/bash
exec "$PYTHON" "$module" "$command" "\$@"
WRAPPER
    chmod +x "$FAKE_SLURM_BIN/$command"
  done
  log "假 Slurm 命令已就位：$FAKE_SLURM_BIN"
}

# 演示求解器要能被模板的 entry_arguments 指到
prepare_solver() {
  mkdir -p "$(dirname "$SOLVER_PATH")"
  cp "$REPO_ROOT/deploy/dev/demo-solver.sh" "$SOLVER_PATH"
  chmod +x "$SOLVER_PATH"
  log "演示求解器：$SOLVER_PATH"
}

backend_env() {
  export MTCASP_DB_HOST="$DB_HOST"
  export MTCASP_DB_PORT="$DB_PORT"
  export MTCASP_DB_NAME="$DB_NAME"
  export MTCASP_DB_USER="$DB_USER"
  export MTCASP_DB_PASSWORD="$DB_PASSWORD"
  export MTCASP_ENV=local
  export MTCASP_LOG_FORMAT=console
  export MTCASP_API_PORT="$API_PORT"
  export MTCASP_API_CORS_ORIGINS="http://localhost:$FRONTEND_PORT"
  export MTCASP_EXECUTOR_URL="http://localhost:$API_PORT"
  export MTCASP_STORAGE_LOCAL_ROOT="$RUN_DIR/objects"
}

wait_for_health() {
  for _ in $(seq 1 60); do
    if curl -fsS "http://localhost:$API_PORT/healthz" >/dev/null 2>&1; then
      return 0
    fi
    sleep 0.5
  done
  err "后端没在预期时间内就绪"
  return 1
}

# ---- 子命令 ----

do_up() {
  [[ -x "$PYTHON" ]] || { err "找不到 Python：$PYTHON（先建虚拟环境并装依赖）"; exit 1; }
  prepare_dirs
  prepare_fake_slurm
  prepare_solver

  backend_env

  # **会话节点镜像**——交互式会话要一台带 sshd 的节点，
  # 镜像不存在就建一个（已有则脚本自己跳过）
  if command -v docker >/dev/null 2>&1; then
    "$REPO_ROOT/deploy/dev/build-session-image.sh" || \
      warn "会话节点镜像没建起来——交互式会话会用不了，其余功能不受影响"
  else
    warn "本机没有 docker，跳过会话节点镜像——交互式会话不可用"
  fi

  log "起后端四个进程…"
  start_process api "$PYTHON" -m mtcasp.entrypoints.api
  wait_for_health
  start_process scheduler "$PYTHON" -m mtcasp.entrypoints.scheduler
  start_process worker "$PYTHON" -m mtcasp.entrypoints.worker
  start_process reconciler "$PYTHON" -m mtcasp.entrypoints.reconciler

  log "准备演示数据（模板的 entry_arguments 指向 $SOLVER_PATH）…"
  "$PYTHON" -m mtcasp.tools.seed \
    --tenant demo --email "$ADMIN_EMAIL" --password "$ADMIN_PASSWORD" \
    --admin --project dft --project-name "第一性原理" \
    --solver-path "$SOLVER_PATH"

  # **三个登录入口各要一个账号**——登录页按身份分了入口，
  # 只有一个账号的话另外两个入口永远登不进去。
  log "准备租户管理员与租户操作员账号…"
  "$PYTHON" -m mtcasp.tools.seed \
    --tenant demo --email "$TENANT_ADMIN_EMAIL" --password "$ADMIN_PASSWORD" \
    --role TENANT_ADMIN --display-name "租户管理员" \
    --no-example-software --solver-path "$SOLVER_PATH"
  "$PYTHON" -m mtcasp.tools.seed \
    --tenant demo --email "$TENANT_OPERATOR_EMAIL" --password "$ADMIN_PASSWORD" \
    --role RESEARCHER --display-name "租户操作员" \
    --join-project dft --project-role RESEARCHER \
    --no-example-software --solver-path "$SOLVER_PATH"

  # **把其余页面填满**——租户、项目、课题组、邀请、知识库、
  # 交互式会话、集群与资源池、配额、价目表、存储快照。
  # 只造一个租户一个项目的话，管理后台与组织页大半是空的
  log "补齐演示数据（租户/项目/课题组/知识库/会话/集群…）…"
  "$PYTHON" -m mtcasp.tools.seed_demo_data \
    --tenant demo --password "$ADMIN_PASSWORD" \
    || warn "演示数据没补齐——不影响其余功能"

  log "注册本地集群…"
  "$PYTHON" -m mtcasp.tools.register_cluster \
    --platform-url "http://localhost:$API_PORT" \
    --email "$ADMIN_EMAIL" --password "$ADMIN_PASSWORD" \
    --slug local-slurm --name "本地测试集群" \
    --workspace-root "$WORKSPACE_ROOT" \
    --state-db-path "$STATE_DB_PATH" \
    --fake-slurm-bin "$FAKE_SLURM_BIN" \
    --env-out "$RUN_DIR/executor.env"

  log "起 Executor（假 Slurm 驱动）…"
  # **先把旧的停掉**——注册集群会换发 Executor 令牌，
  # 老进程还攥着旧令牌，心跳被判 401，集群随即变成"不健康"，
  # 之后所有作业都派不出去（表现为作业一直停在"等待重试"）
  stop_process executor
  # shellcheck disable=SC1091
  set -a && source "$RUN_DIR/executor.env" && set +a
  export FAKE_SLURM_STATE="$FAKE_SLURM_STATE"
  # **module 命令名在 SlurmAdapter 里是硬编码的、不可配**——
  # 集群快照报什么软件可用全靠它，所以假 Slurm 的 bin 必须进 PATH
  export PATH="$FAKE_SLURM_BIN:$PATH"
  start_process executor "$PYTHON" -m mtcasp.cluster_executor

  # **工作台得有东西可看**——空库打开只有一片"没有进行中的作业"，
  # 看不出平台到底工作没工作
  log "提交演示任务…"
  "$PYTHON" -m mtcasp.tools.submit_demo_job \
    --platform-url "http://localhost:$API_PORT" \
    --email "$ADMIN_EMAIL" --password "$ADMIN_PASSWORD" \
    --project-slug dft --count 2 --session \
    || warn "演示任务没提交上去——不影响其余功能"

  # **其余项目也各来一批**——只有一个项目有数据的话，
  # 按项目筛的页面（用量、作业、成本）全是一列一模一样的结果
  log "其余项目也提交演示任务…"
  while IFS='|' read -r slug label; do
    [[ -z "$slug" ]] && continue
    "$PYTHON" -m mtcasp.tools.submit_demo_job \
      --platform-url "http://localhost:$API_PORT" \
      --email "$ADMIN_EMAIL" --password "$ADMIN_PASSWORD" \
      --project-slug "$slug" --count 2 --name-prefix "${label}·" \
      || warn "$slug 的演示任务没提交上去——不影响其余功能"
  done <<'PROJECTS'
md|分子动力学
combustion|燃烧与传热
phonon|声子与热输运
PROJECTS

  if [[ -d "$REPO_ROOT/frontend/node_modules" ]]; then
    log "起前端…"
    # **三个流全部重定向**——否则后台的 pnpm 仍持有本脚本的 stdout 管道，
    # 调用方会一直等脚本退出。
    ( cd "$REPO_ROOT/frontend" && exec env VITE_BACKEND_ORIGIN="http://localhost:$API_PORT" \
        VITE_DEMO_ACCOUNTS="true" \
        pnpm dev --port "$FRONTEND_PORT" ) >"$LOG_DIR/frontend.log" 2>&1 < /dev/null &
    echo $! >"$PID_DIR/frontend.pid"
    log "前端已启动（PID $(pid_of frontend)），日志 $LOG_DIR/frontend.log"
  else
    log "跳过前端——依赖没装（先在 frontend/ 跑 pnpm install）"
  fi

  cat <<EOF

全栈已起：
  前端      http://localhost:$FRONTEND_PORT
  后端      http://localhost:$API_PORT
  探活      curl http://localhost:$API_PORT/healthz
  日志      $LOG_DIR

登录账号（按登录页的三个入口分）：

  平台管理员    $ADMIN_EMAIL / $ADMIN_PASSWORD
  租户管理员    $TENANT_ADMIN_EMAIL / $ADMIN_PASSWORD
  租户操作员    $TENANT_OPERATOR_EMAIL / $ADMIN_PASSWORD

  两个租户账号登录时要填租户标识：demo

停止：$0 down
EOF
}

do_down() {
  for name in frontend executor worker reconciler scheduler api; do
    stop_process "$name"
  done
  log "全栈已停"
}

do_status() {
  for name in api scheduler worker reconciler executor frontend; do
    if is_running "$name"; then
      printf '  %-12s 运行中（PID %s）\n' "$name" "$(pid_of "$name")"
    else
      printf '  %-12s 未运行\n' "$name"
    fi
  done
}

case "${1:-up}" in
  up) do_up ;;
  down) do_down ;;
  status) do_status ;;
  *) err "未知子命令：$1（可用 up / down / status）"; exit 1 ;;
esac
