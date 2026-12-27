#!/usr/bin/env bash
# 构建交互式会话的节点镜像。
#
# **会话节点要有 sshd**——SSH 接入靠它；
# Web 终端走容器 exec，不需要 sshd，但镜像里没有它 SSH 就是死的。
#
# 用法：
#   ./deploy/dev/build-session-image.sh            # 构建（已有镜像则跳过）
#   ./deploy/dev/build-session-image.sh --force    # 强制重建
#
# 镜像是"一次性的"：会话结束节点就销毁，口令跟着失效。

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
IMAGE_NAME="${SESSION_IMAGE:-mtcasp-session:local}"
FORCE=0

for arg in "$@"; do
  case "$arg" in
    --force) FORCE=1 ;;
    *) printf '未知参数: %s\n' "$arg" >&2; exit 1 ;;
  esac
done

log() { printf '\033[36m[dev]\033[0m %s\n' "$*"; }
err() { printf '\033[31m[dev]\033[0m %s\n' "$*" >&2; }

if ! command -v docker >/dev/null 2>&1; then
  err "本机没有 docker，无法构建会话节点镜像"
  exit 1
fi

if [[ "$FORCE" -eq 0 ]] && docker image inspect "$IMAGE_NAME" >/dev/null 2>&1; then
  log "镜像 $IMAGE_NAME 已存在，跳过构建（要重建加 --force）"
  exit 0
fi

BUILD_DIR="$(mktemp -d)"
cleanup() { rm -rf "$BUILD_DIR"; }
trap cleanup EXIT

cat >"$BUILD_DIR/Dockerfile" <<'DOCKERFILE'
FROM alpine:3.20

# 换源：默认 CDN 在国内很慢，aliyun 镜像快一个数量级
RUN sed -i 's/dl-cdn.alpinelinux.org/mirrors.aliyun.com/' /etc/apk/repositories

# sshd 提供 SSH 接入；bash/python3/procps 是调试时常用的家伙什
RUN apk add --no-cache openssh bash python3 curl procps \
 && ssh-keygen -A \
 && printf 'PermitRootLogin yes\nPasswordAuthentication yes\n' >> /etc/ssh/sshd_config \
 && mkdir -p /run/sshd

# sshd 在前台跑——容器的主进程得活着，容器才活着
CMD ["/usr/sbin/sshd", "-D", "-e"]
DOCKERFILE

log "构建镜像 $IMAGE_NAME"
docker build -t "$IMAGE_NAME" "$BUILD_DIR"
log "镜像 $IMAGE_NAME 构建完成"
