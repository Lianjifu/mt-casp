#!/usr/bin/env bash
# 演示求解器。
#
# **产物落在 output/，日志落在 logs/**——Executor 从这两个目录收集，
# 写错地方会被当成日志而不是结果文件。
#
# 输出的 result.txt 要能被 demo 解析器认出来：
# 每行一个 `key = value [unit]`。
#
# **把收到的参数原样写回去**——参数扫描的每个分片参数不同，
# 产物也不同；写死成同一份输出，扫描页看起来就只是同一个作业跑了十二遍。

set -euo pipefail

mkdir -p output

{
  echo "# 演示计算结果"
  # **参数回显**——flag 名去掉前缀就是指标名。
  # 模板没声明的参数渲染不出来，这里出现的都是模板批准的。
  for arg in "$@"; do
    case "$arg" in
      --*=*)
        name="${arg%%=*}"
        name="${name#--}"
        value="${arg#*=}"
        # **只写合法标识符**——解析器的指标名不允许横线与点
        if [[ "$name" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]]; then
          echo "$name = $value"
        fi
        ;;
    esac
  done
  echo "converged = true"
  echo "energy_per_atom = -3.21 eV"
  echo "scf_iterations = 42"
} > output/result.txt

echo "求解完成，产物写入 output/result.txt"
