# 后端

控制平面后端。模块化单体 + 独立 Scheduler / Worker / Reconciler + 独立 Cluster Executor。

设计与任务清单见 [../docs/01-backend.md](../docs/01-backend.md) 与 [../docs/04-backend-tasklist.md](../docs/04-backend-tasklist.md)。

## 快速开始（Docker 单实例）

```bash
cd deploy/compose
docker compose up -d --build
curl http://localhost:8000/healthz
curl http://localhost:8000/readyz
```

compose 只依赖 Postgres：消息总线走进程内实现，对象存储写本地卷 `objects`。
四个进程共用同一镜像、单副本运行，需要扩容时再接入 RabbitMQ / S3。

## 本地开发

```bash
cd backend
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env

# 起一个 Postgres（本地已有的实例也可以）
docker compose -f ../deploy/compose/docker-compose.yml up -d postgres

alembic upgrade head
python -m mtcasp.entrypoints.api
```

## 目录约定

| 目录 | 职责 | 约束 |
| --- | --- | --- |
| `src/mtcasp/domain/` | 纯领域逻辑 | 不 import 任何框架 |
| `src/mtcasp/application/` | 用例编排 | 一个公开方法 = 一个事务边界 |
| `src/mtcasp/infrastructure/` | 框架与外部依赖实现 | 实现 domain 定义的 Protocol |
| `src/mtcasp/interfaces/` | HTTP 协议转换 | 不写业务分支 |
| `src/mtcasp/entrypoints/` | 四个进程入口 | 只做装配与生命周期 |
| `migrations/` | Alembic 迁移 | 每次变更一个版本，禁止改历史 |
| `tests/` | 单元 / 集成 / 端到端 | `domain` 层零 mock |

## 进程与职责

| 进程 | 入口 | 职责 |
| --- | --- | --- |
| API | `python -m mtcasp.entrypoints.api` | 对外接口、任务提交、结果查询 |
| Scheduler | `python -m mtcasp.entrypoints.scheduler` | 领取任务、过滤评分、原子预占、派发 |
| Worker | `python -m mtcasp.entrypoints.worker` | 采集、解析、归档、计量 |
| Reconciler | `python -m mtcasp.entrypoints.reconciler` | 平台 / Executor / Slurm 三方对账 |

跨进程事件以数据库为准：Worker 轮询 `outbox_events` / `executor_commands` 领取工作，
进程内消息总线只承担同进程唤醒，不作为跨进程投递通道。

## 命令

```bash
ruff check . && ruff format --check .   # 静态检查与格式
mypy                                   # 严格类型检查（domain 层零 Any）
pytest                                 # 单元测试
alembic upgrade head                   # 迁移
alembic downgrade -1                   # 回滚（迁移必须可往返）
```

## 当前实现范围

框架已就绪：分层结构、配置加载、结构化日志与 request_id 贯穿、统一错误体、数据库引擎与
会话边界、Alembic 迁移链、进程内消息总线、本地文件对象存储、四个进程入口与优雅停机、
健康探针、基础测试。

领域功能按 [../docs/04-backend-tasklist.md](../docs/04-backend-tasklist.md) 逐条实现，
当前已完成的部分在迁移 `0001_core_identity`（租户、用户、成员、项目、项目成员）。
