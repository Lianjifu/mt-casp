#!/usr/bin/env bash
# 演示求解器。
#
# **产物落在 output/，日志落在 logs/**——Executor 从这两个目录收集，
# 写错地方会被当成日志而不是结果文件。
#
# 输出的 result.txt 要能被 demo 解析器认出来：
# 每行一个 `key = value [unit]`。

set -euo pipefail

STEPS_ARG=""
for arg in "$@"; do
  case "$arg" in
    --steps=*) STEPS_ARG="${arg#--steps=}" ;;
  esac
done

mkdir -p output

cat > output/result.txt <<RESULT
# 演示计算结果
steps = ${STEPS_ARG:-100}
converged = true
energy_per_atom = -3.21 eV
scf_iterations = 42
RESULT

echo "求解完成，产物写入 output/result.txt"
