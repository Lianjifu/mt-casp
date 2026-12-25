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

首次使用需要造一个可登录的账号（迁移只管结构，演示数据由显式命令生成）：

```bash
cd backend
python -m mtcasp.tools.seed --tenant demo --email admin@example.com \
    --password 'ChangeMe123!' --admin --project dft --project-name "第一性原理"
```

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
| `src/mtcasp/tools/` | 运维与开发工具 | 种子数据、契约导出 |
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

## 已实现的能力

| 能力 | 说明 |
| --- | --- |
| 认证 | 账号密码登录、访问令牌（JWT，15 分钟）、刷新令牌轮换与吊销、登出 |
| 租户上下文 | `X-Tenant-Id` 接受租户标识（slug）或 UUID；跨租户访问一律 404 |
| 权限 | 角色→能力映射（ADR-5 优先级链），每次请求重算；平台管理员访问科研数据需独立授权 |
| 项目 | 创建 / 列表（游标分页）/ 详情 / 更新（乐观锁）/ 成员管理 |
| 基础设施 | 配置与日志、request_id 贯穿、统一错误体、迁移链、单实例 Compose、CI |

## 命令

```bash
ruff check . && ruff format --check .   # 静态检查与格式
mypy                                   # 严格类型检查（domain 层零 Any）
pytest -m "not integration"            # 单元测试
pytest -m integration                   # 集成测试（需要 PostgreSQL）
alembic upgrade head                   # 迁移
alembic downgrade base                 # 回滚（迁移必须可往返）
alembic check                          # ORM 与迁移是否漂移
python -m mtcasp.tools.export_openapi openapi.json   # 导出契约（CI 会校验其与代码同步）
```

集成测试默认用 testcontainers 起库；也可用 `MTCASP_TEST_DATABASE_URL` 指定现成的库
（**会先删掉平台自己的表再由迁移重建**，只用于测试库）。
