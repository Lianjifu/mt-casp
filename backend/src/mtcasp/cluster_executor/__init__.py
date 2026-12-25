"""Cluster Executor 独立包。

**Executor 部署在集群登录节点上**，与平台控制面之间只有出站 HTTP——
集群不需要开放入站端口（ADR-1）。

包内分层：

- ``core/``：进程骨架、长轮询、命令执行、工作目录、输入准备、结果采集；
- ``adapters/``：调度器适配（Slurm，未来可加 PBS）；
- ``store/``：本地 SQLite 提交记录，防回执丢失与重复提交；
- ``testing/``：假 Slurm 集群替身，供测试驱动。
"""
