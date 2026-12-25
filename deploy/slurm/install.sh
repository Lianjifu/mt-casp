#!/usr/bin/env bash
# Cluster Executor 部署脚本（EXE-14）。
#
# 用法：
#   sudo ./install.sh --platform-url https://platform.internal --cluster-id <uuid>
#
# 脚本做四件事：装 Python 包、建服务账号与目录、写 systemd unit、启动服务。
# 令牌**不在命令行里传**——交互式读入，避免留在 shell 历史里。

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PREFIX="${PREFIX:-/opt/mtcasp}"
STATE_DIR="${STATE_DIR:-/var/lib/mtcasp-executor}"
CONF_DIR="${CONF_DIR:-/etc/mtcasp-executor}"
SERVICE_NAME="mtcasp-executor"
SERVICE_USER="mtcasp-executor"

PLATFORM_URL=""
CLUSTER_ID=""

usage() {
    cat <<'EOF'
用法: install.sh --platform-url <url> --cluster-id <uuid> [--prefix <dir>]

  --platform-url   平台控制面地址（必填）
  --cluster-id     本集群标识 UUID（必填）
  --prefix         安装前缀，默认 /opt/mtcasp
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --platform-url) PLATFORM_URL="$2"; shift 2 ;;
        --cluster-id) CLUSTER_ID="$2"; shift 2 ;;
        --prefix) PREFIX="$2"; shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "未知参数: $1" >&2; usage; exit 2 ;;
    esac
done

if [[ -z "$PLATFORM_URL" || -z "$CLUSTER_ID" ]]; then
    usage
    exit 2
fi

echo "==> 安装 Python 包到 $PREFIX"
python3 -m venv "$PREFIX"
"$PREFIX/bin/pip" install --upgrade pip
# 从当前目录的 backend 装（仓库内部署）
"$PREFIX/bin/pip" install "$(pwd)/backend"

echo "==> 建服务账号与目录"
if ! id "$SERVICE_USER" >/dev/null 2>&1; then
    useradd --system --home-dir "$STATE_DIR" --shell /usr/sbin/nologin "$SERVICE_USER"
fi
mkdir -p "$STATE_DIR" "$CONF_DIR" /workspace
chown -R "$SERVICE_USER:$SERVICE_USER" "$STATE_DIR"
# 工作目录按"同组可读"设置——同租户可见，跨租户不可读
chmod 750 /workspace

echo "==> 读取集群令牌"
read -rsp "集群令牌（不会回显）: " TOKEN
echo
read -rp "再次输入以确认: " TOKEN_CONFIRM
if [[ "$TOKEN" != "$TOKEN_CONFIRM" ]]; then
    echo "两次输入不一致" >&2
    exit 1
fi

echo "==> 写配置"
# 令牌单独放一个 0600 的文件，unit 通过 EnvironmentFile 读
cat > "$CONF_DIR/executor.env" <<EOF
MTCASP_EXECUTOR_TOKEN=$TOKEN
EOF
chmod 600 "$CONF_DIR/executor.env"
chown "$SERVICE_USER:$SERVICE_USER" "$CONF_DIR/executor.env"

echo "==> 写 systemd unit"
sed -e "s|__PREFIX__|$PREFIX|g" \
    -e "s|__PLATFORM_URL__|$PLATFORM_URL|g" \
    -e "s|__CLUSTER_ID__|$CLUSTER_ID|g" \
    "$SCRIPT_DIR/mtcasp-executor.service.in" > "/etc/systemd/system/$SERVICE_NAME.service"

systemctl daemon-reload
systemctl enable "$SERVICE_NAME"
systemctl restart "$SERVICE_NAME"

echo "==> 完成"
systemctl status "$SERVICE_NAME" --no-pager || true
