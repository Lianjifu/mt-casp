"""多租户算力与作业调度运营平台 — 控制平面后端。

分层约定（见 docs/01-backend.md）：

* ``domain``         纯领域逻辑，不依赖任何框架。
* ``application``    用例编排，一个公开方法 = 一个事务边界。
* ``infrastructure`` 实现 domain 定义的 Protocol。
* ``interfaces``     协议转换（HTTP ↔ 用例）。
"""

__version__ = "0.1.0"
