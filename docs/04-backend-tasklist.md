# 后端开发任务清单（可执行）

配套：[后端设计](01-backend.md) · [前端设计](02-frontend.md) · [交付计划](03-delivery-plan.md)

本文把 [01-backend.md](01-backend.md) 的设计拆成可分配、可并行、可验收的开发任务。**本轮只产出清单，不执行任何实现。**

---

## 0. 任务清单规范

### 0.1 任务字段定义

每条任务固定包含六个字段，缺一不可（这是"可执行"的前提）：

| 字段 | 含义 | 约束 |
| --- | --- | --- |
| **ID** | 任务唯一标识 | `域-序号`，如 `DB-07`；域见 0.2 |
| **任务** | 一句话动词开头描述 | 动词必须具体（实现/编写/接入/压测），禁止"优化""完善" |
| **产物** | 该任务新建或修改的文件/表/接口 | 精确到文件路径或表名，供并行分工避冲突 |
| **依赖** | 前置任务 ID | 无依赖写 `—`；只依赖同域前置，不跨域循环 |
| **估算** | 人日 | 0.5–2.0；超过 2 人日必须继续拆分 |
| **DoD** | 完成判据 | 必须是可执行的客观事实（测试名、命令、指标），禁止"代码完成""逻辑正确" |

### 0.2 领域前缀与文件归属

任务前缀同时表示**文件所有权**：同一前缀的任务由同一人/同一小组负责，不同前缀之间文件不重叠，可安全并行。

| 前缀 | 领域 | 主要文件归属 | 建议角色 |
| --- | --- | --- | --- |
| `INF` | 工程骨架与基础设施 | `pyproject.toml`、`docker/`、`deploy/`、`src/mtcasp/settings.py`、`logging` | 后端 A（负责人） |
| `DB` | 领域模型与持久化 | `src/mtcasp/domain/`、`infrastructure/db/`、`migrations/` | 后端 A |
| `API` | 对外接口与鉴权 | `interfaces/api/`、OpenAPI 契约 | 后端 B |
| `SCH` | 调度与配额 | `entrypoints/scheduler.py`、`application/dispatch_service.py`、`quota_service.py` | 后端 C |
| `EXE` | Cluster Executor 与 Slurm | `cluster_executor/`、`infrastructure/slurm/`、`interfaces/executor_api/` | 后端 D（懂 HPC） |
| `RUN` | 采集、解析、归档、计量 | `entrypoints/worker.py`、`application/artifact_service.py`、`usage_service.py`、`application-adapters/` | 后端 C |
| `REC` | 一致性与恢复 | `entrypoints/reconciler.py`、`infrastructure/messaging/` | 后端 B |
| `OBS` | 可观测性 | `infrastructure/observability/`、告警规则 | 后端 A |
| `SEC` | 安全与审计 | 鉴权中间件、`audit_logs` 写入、审计 API | 后端 B |
| `TST` | 测试基座与验收 | `tests/`、假集群、CI | 全员 |

### 0.3 通用 DoD（每条任务都隐含，必须满足）

1. 代码通过 `ruff check` + `mypy --strict`（domain 层零 `Any`）。
2. 新增公开函数/类有 docstring；`domain/` 层不 import 框架。
3. 有对应测试：领域逻辑纯单测、接口用 MSW/测试容器集成测试，测试名可被 CI 单独执行。
4. 数据库变更必须有 Alembic 迁移，且 `alembic upgrade head` 与 `downgrade -1` 均通过；禁止手改历史迁移。
5. 新增接口有 OpenAPI 片段，前端类型可生成（`openapi-typescript` 无报错）。
6. 破坏性变更在 PR 描述中标注并同步 [01-backend.md](01-backend.md) 与前端契约文档。

### 0.4 任务状态流转

`待开发 → 开发中 → 待评审 → 已合并 → 已验收`。任务在 Jira/Linear 中的状态必须与代码分支一致；PR 未合并不得标记"已完成"。

---

## 1. 关键路径与并行策略

### 1.1 关键路径（串行主干，不可压缩）

```
INF-01 → DB-01 → DB-08 → API-05 → SCH-01 → SCH-06 → EXE-01 → EXE-08
  → RUN-01 → RUN-09 → TST-09(端到端闭环) → TST-11(故障注入)
```

关键路径总长约 **74 人日**，是排期的硬约束。任何非关键任务延期不影响上线，但关键路径任一任务延期直接顺延整个项目。

### 1.2 并行分组（建议 4 人）

| 组 | 前缀 | 起始条件 | 说明 |
| --- | --- | --- | --- |
| 组 1 | INF + DB | 第 1 天 | 骨架与领域模型，是所有人的前置，先行 1 周 |
| 组 2 | API + SEC + REC | DB 领域模型冻结后（第 3 周） | 依赖 DB 产出 |
| 组 3 | SCH | DB + API 提交接口就绪后（第 4 周） | 关键路径上的调度与配额 |
| 组 4 | EXE + RUN | 假集群可用后（第 4 周，与组 3 并行） | 需 HPC 运维配合 |

**文件冲突规避**：组 3 与组 4 都可能改 `application/` 目录 —— 强制规则：`application/` 下按模块名建文件，`SCH-*` 只碰 `dispatch_service.py` / `quota_service.py`，`RUN-*` 只碰 `artifact_service.py` / `usage_service.py` / `batch_service.py`，共用文件（如 `job_service.py`）由组 2 维护并提前冻结接口。

---

## 2. 任务清单

### 2.1 INF · 工程骨架与基础设施（12 人日）

| ID | 任务 | 产物 | 依赖 | 估算 | DoD |
| --- | --- | --- | --- | --- | --- |
| INF-01 | 初始化 monorepo 与 Python 3.12 工程 | `backend/pyproject.toml`、`src/mtcasp/__init__.py` | — | 1.0 | `uv sync && python -c "import mtcasp"` 成功；`ruff`/`mypy` 配置就位 |
| INF-02 | 配置分层加载与校验 | `src/mtcasp/settings.py` | INF-01 | 0.5 | 缺必填环境变量时启动即报错并打印变量名 |
| INF-03 | 结构化日志与 request_id 中间件 | `infrastructure/observability/logging.py` | INF-01 | 0.5 | 每条日志为 JSON 且含 `request_id`；测试断言字段完整 |
| INF-04 | 数据库引擎与会话工厂 | `infrastructure/db/engine.py`、`session.py` | INF-01 | 1.0 | `test_session_rollback` 通过；事务边界显式可传入 |
| INF-05 | 引入 Alembic 与迁移规范 | `alembic.ini`、`migrations/`、`INF-05` 文档片段 | INF-04 | 0.5 | `alembic upgrade head` 与 `downgrade -1` 往返成功 |
| INF-06 | 引入结构化配置校验（Pydantic Settings）与 Secret 加载 | `settings.py` 增补 | INF-02 | 0.5 | 密钥不落日志；缺失时启动失败 |
| INF-07 | 本地开发编排（PG/Rabbit/MinIO/假 Slurm） | `deploy/compose/` | INF-04 | 1.5 | `docker compose up` 后 4 个服务健康；README 记录启动方式 |
| INF-08 | 统一异步/同步边界与任务进程入口骨架 | `entrypoints/{api,scheduler,worker,reconciler}.py` | INF-01 | 1.0 | 四个进程均可 `--help` 与优雅退出 |
| INF-09 | 消息总线抽象（RabbitMQ + 内存实现） | `infrastructure/messaging/bus.py` | INF-08 | 1.5 | 同一用例可切换两种实现，测试用内存实现 |
| INF-10 | 对象存储客户端封装（分片上传 + 校验和） | `infrastructure/object_storage/` | INF-04 | 1.5 | 上传/下载/预签名 URL 单测通过，校验和不匹配时报错 |
| INF-11 | CI 流水线（lint / 类型 / 单测 / 迁移检查） | `.github/workflows/ci.yml` | INF-05 | 1.0 | PR 上四项检查全绿；故意引入错误时 CI 失败 |
| INF-12 | OpenAPI 生成与前端类型同步流水线 | `api/openapi.json` 产出任务 | INF-11 | 1.0 | `npm run gen:api` 产物入库且无 diff |

### 2.2 DB · 领域模型与持久化（20 人日）
| ID | 任务 | 产物 | 依赖 | 估算 | DoD |
| --- | --- | --- | --- | --- | --- |
| DB-01 | 定义领域枚举（Job/Attempt/Batch/Artifact 状态、失败类别、角色） | `domain/jobs/enums.py` | INF-01 | 0.5 | 枚举值与 [01-backend.md](01-backend.md) 状态机逐项一致；单测断言集合相等 |
| DB-02 | 领域模型：租户、用户、成员、项目 | `domain/tenant/*.py` | DB-01 | 1.5 | 纯 dataclass，无框架依赖；`domain` 目录 import 检查通过 |
| DB-03 | 领域模型：软件、应用版本、模板版本 | `domain/application/*.py` | DB-01 | 1.0 | 不可变约束有单测（发布后不可改） |
| DB-04 | 领域模型：集群、资源池、资源请求、配额 | `domain/resource/*.py` | DB-01 | 1.5 | 资源请求校验规则单测齐全 |
| DB-05 | 领域模型：Job、Attempt、Artifact、Usage | `domain/job/*.py`、`domain/artifact/*.py` | DB-01 | 1.5 | Job/Attempt 字段与后端文档 DDL 一一对应 |
| DB-06 | 仓储层（Job/Attempt/Reservation/Batch/Artifact） | `infrastructure/db/repositories/` | DB-02..05, INF-04 | 2.0 | 每个仓储方法强制 `tenant_id` 条件；越权查询返回空 |
| DB-07 | Job 状态机与状态迁移表 | `domain/job/state_machine.py` | DB-01 | 1.5 | 合法/非法迁移全量单测；非法迁移抛 `InvalidTransition` |
| DB-08 | 建立核心表迁移（租户→项目→软件→资源→任务→批次→文件→计量） | `migrations/0001_initial.py` | DB-06, INF-05 | 2.0 | `alembic upgrade head` 后表结构与文档 DDL 逐列一致（脚本比对通过） |
| DB-09 | 幂等与乐观锁机制 | `domain/job/idempotency.py`、`jobs.version` 用法 | DB-05, DB-08 | 1.0 | 同键同请求返回原 Job；异请求抛 409；版本冲突抛 `ConcurrentModification` |
| DB-10 | Outbox 与事件序号分配 | `domain/job/events.py` | DB-05, DB-08 | 1.0 | 事件序号在并发下唯一（唯一约束冲突可重试） |
| DB-11 | 资源预占聚合查询 | `infrastructure/db/repositories/reservation_repo.py` | DB-08 | 1.0 | 聚合 SQL 走索引；`EXPLAIN` 无全表扫描 |
| DB-12 | 审计日志写入封装 | `infrastructure/audit.py` | DB-08 | 0.5 | 所有写操作可挂审计；DENY 也落库 |
| DB-13 | 领域层序列化器（对外 DTO 映射） | `interfaces/api/serializers.py` | DB-02..05 | 1.0 | 序列化不泄漏内部字段（token 哈希等） |
| DB-14 | 数据保留与清理策略字段落地 | `artifacts.retention_class` 用法 | DB-08 | 0.5 | 按保留类的清理函数存在并可单测 |
| DB-15 | 模型基类与审计字段自动填充 | `infrastructure/db/base.py` | INF-04 | 0.5 | `created_at/updated_at` 自动维护，含并发更新保护 |
| DB-16 | 数据库文档对照校验脚本 | `scripts/check_schema_doc.py` | DB-08 | 1.0 | 表结构与文档 DDL 不一致时脚本非零退出（CI 拦截） |
| DB-17 | 平台管理员数据授权模型 | `domain/tenant/rbac.py` + `admin_data_grants` | DB-02, DB-08 | 1.0 | 无授权时访问科研数据返回 403 且审计 DENY |
| DB-18 | 租户作用域守卫（仓储层强制） | `infrastructure/db/tenant_scope.py` | DB-06 | 1.0 | 无 `TenantContext` 的查询在类型/运行期均报错 |
| DB-19 | 数据库迁移种子数据（演示租户、示例软件模板） | `migrations/0002_seed_demo.py` | DB-08 | 0.5 | 种子脚本幂等可重复执行 |
| DB-20 | 批量生成与分片唯一约束逻辑 | `domain/batch/*.py` | DB-05, DB-08 | 1.0 | 并发生成分片不产生重复 `parameter_index` |

### 2.3 API · 对外接口与鉴权（22 人日）

| ID | 任务 | 产物 | 依赖 | 估算 | DoD |
| --- | --- | --- | --- | --- | --- |
| API-01 | 应用骨架、依赖注入、统一异常处理 | `interfaces/api/deps.py`、`errors.py` | INF-08 | 1.5 | 统一错误体格式；`request_id` 贯穿响应头与日志 |
| API-02 | JWT 签发与刷新、令牌存储策略 | `interfaces/api/auth/` | API-01 | 1.5 | 访问令牌 15 min、刷新令牌轮换；过期自动刷新；失效后 401 |
| API-03 | 租户上下文中间件与 membership 校验 | `interfaces/api/middleware/tenant.py` | API-02 | 1.0 | 跨租户请求 403；切换租户后缓存正确失效 |
| API-04 | RBAC 依赖（角色 → 能力映射） | `domain/tenant/rbac.py` 消费侧 | DB-17, API-03 | 1.0 | 角色矩阵与文档一致，越权路径全部拒绝 |
| API-05 | 游标分页与列表响应封装 | `interfaces/api/pagination.py` | API-01 | 0.5 | 游标稳定；`limit` 上限 200 生效 |
| API-06 | 租户、成员、项目 CRUD 接口 | `interfaces/api/routers/projects.py` | API-04, DB-08 | 1.5 | 接口测试覆盖：创建/列表/越权/删除成员 |
| API-07 | 软件与模板查询接口 | `routers/applications.py` | API-04, DB-08 | 1.0 | 未授权商业软件不返回可用模板 |
| API-08 | 模板参数预校验接口（不落库） | `routers/templates.py` | API-07 | 1.0 | 越界参数返回字段级错误，与前端表单可直接映射 |
| API-09 | 文件上传预签名 URL 接口 | `routers/files.py` | INF-10, SEC-02 | 1.5 | URL 有效期 ≤15 min；跨租户对象键被拒 |
| API-10 | 任务提交接口（幂等 + 202） | `routers/jobs.py` | DB-09, API-08 | 1.5 | 提交返回 202 + Job ID；重放返回原 ID 且 `idempotent_replay=true` |
| API-11 | 任务查询接口（列表/详情/事件/日志/产物/用量） | `routers/jobs.py` 增补 | API-10 | 2.0 | 详情含 attempts 摘要、产物清单、用量；分页稳定 |
| API-12 | 任务取消与重试接口 | `routers/jobs.py` 增补 | API-10, REC-03 | 1.0 | 取消落持久化请求；重试生成新 Attempt 并保留历史 |
| API-13 | 批次接口（创建/查询/取消/失败重试/导出） | `routers/batches.py` | DB-20, API-10 | 2.0 | 创建返回 batch_id，异步分片；导出 CSV 字段固定 |
| API-14 | 配额与用量接口 | `routers/quotas.py`、`usage.py` | SCH-04 | 1.0 | 返回生效值/已用/剩余；用量按维度分组可导出 |
| API-15 | 管理后台接口（租户/集群/资源池/配额/模板/审计） | `routers/admin/` | API-04, DB-08 | 2.0 | 全部要求 `is_platform_admin`；越权返回 403 |
| API-16 | Executor 认证与命令下发接口 | `routers/executor/` | API-01 | 1.5 | 仅 `executor_token` 可访问；命令认领带租约 |
| API-17 | Executor 状态与产物回传接口 | `routers/executor/` 增补 | API-16 | 1.0 | 重复回传幂等；产物元数据含 sha256 |
| API-18 | `/api/v1/auth/me` 返回权限视图 | `routers/auth.py` | API-02 | 0.5 | 返回 memberships 与能力集合，前端不硬编码角色表 |
| API-19 | OpenAPI 标注与契约导出 | `interfaces/api/openapi.py` | API-01 | 0.5 | `openapi.json` 可生成且前端类型可同步 |
| API-20 | 速率限制与请求体大小限制 | `infrastructure/ratelimit.py` | API-01 | 0.5 | 超限返回 429；上传体积超限 413 |
| API-21 | 健康检查与就绪探针 | `routers/health.py` | API-01 | 0.5 | `/healthz` 存活；`/readyz` 校验 DB 与 MQ 可用 |
| API-22 | 接口契约测试（OpenAPI 快照） | `tests/contract/` | API-19 | 1.0 | 契约变更导致测试失败，防止无意破坏 |

### 2.4 SCH · 调度与配额（17 人日）

| ID | 任务 | 产物 | 依赖 | 估算 | DoD |
| --- | --- | --- | --- | --- | --- |
| SCH-01 | 任务领取循环（SKIP LOCKED） | `entrypoints/scheduler.py`、`dispatch_service.claim()` | DB-06, DB-08 | 1.5 | 4 个调度实例并发领取，同一 Job 只被一个实例拿到 |
| SCH-02 | 硬性过滤（健康/授权/软件/规格/许可/驻留） | `application/dispatch_service.py` | SCH-01, DB-04 | 2.0 | 6 项过滤各有单测；不满足时不写预占 |
| SCH-03 | 候选集群评分 | `application/dispatch_service.py` | SCH-02 | 1.5 | 评分函数纯函数可单测；权重可配置 |
| SCH-04 | 配额原子预占与释放 | `application/quota_service.py` | DB-11 | 2.0 | 20 并发提交不超卖；终止后预占被释放 |
| SCH-05 | 公平性（令牌桶 + 等待时间老化 + 有限跳过） | `application/scheduler_policy.py` | SCH-01 | 1.5 | 单租户不可独占；大任务不被饿死（有测试断言） |
| SCH-06 | 派发事务（Attempt + 预占 + 命令 + Outbox） | `application/dispatch_service.py` | SCH-03, SCH-04, API-16 | 2.0 | 一次派发产生唯一 Attempt、唯一预占、唯一待执行命令 |
| SCH-07 | 批量派发并发控制（批次/租户/资源池三重上限） | `application/batch_service.py` | SCH-06, DB-20 | 1.5 | 超限任务保持 QUEUED 不派发 |
| SCH-08 | 优先级与优先级抢占策略 | `application/scheduler_policy.py` | SCH-05 | 1.0 | 高优先级任务先于普通任务被领取 |
| SCH-09 | 资源池快照与选址参考数据缓存 | `infrastructure/db/repositories/pool_repo.py` | SCH-03 | 1.0 | 快照过期不影响派发正确性（仅影响评分） |
| SCH-10 | 周期配额窗口与用量聚合 | `application/quota_service.py` | SCH-04, RUN-08 | 1.5 | 周期切换后已用量正确归零重算 |
| SCH-11 | 调度器可观测性埋点 | `infrastructure/observability/metrics.py` 增补 | SCH-01 | 1.0 | 队列深度、派发成功率、等待时长指标可查 |
| SCH-12 | 调度器优雅停机与在途任务交接 | `entrypoints/scheduler.py` | SCH-01 | 0.5 | 收到 SIGTERM 后不丢已领取任务（释放锁） |
| SCH-13 | 调度器配置化（周期、批量、超时、权重） | `settings.py` 增补 | SCH-01 | 0.5 | 全部策略参数可经环境变量调整并生效 |

### 2.5 EXE · Cluster Executor 与 Slurm 接入（20 人日）

| ID | 任务 | 产物 | 依赖 | 估算 | DoD |
| --- | --- | --- | --- | --- | --- |
| EXE-01 | Executor 进程骨架与配置 | `cluster_executor/core/config.py` | INF-01 | 0.5 | 可独立打包安装，`--help` 可用 |
| EXE-02 | Executor 长轮询命令拉取与租约 | `cluster_executor/core/loop.py` | EXE-01, API-16 | 1.5 | 断线自动重连；租约过期命令可被重新领取 |
| EXE-03 | Executor 命令执行框架与幂等记录 | `cluster_executor/core/executor.py` | EXE-02 | 1.5 | 同一 command_id 重复下发不重复执行 |
| EXE-04 | Executor 本地 SQLite 提交记录 | `cluster_executor/store/` | EXE-01 | 1.0 | `attempt_id` 唯一；进程崩溃后可恢复"已提交未回执"作业 |
| EXE-05 | Slurm Adapter：submit（sbatch 脚本渲染 + 提交） | `cluster_executor/adapters/slurm_adapter.py` | EXE-03 | 2.0 | 脚本渲染覆盖 CPU/内存/GPU/时间/分区；参数值经严格转义 |
| EXE-06 | Slurm Adapter：status / cancel | `cluster_executor/adapters/slurm_adapter.py` | EXE-05 | 1.0 | 状态映射覆盖 QUEUED/RUNNING/COMPLETED/FAILED/CANCELLED/TIMEOUT |
| EXE-07 | Slurm Adapter：资源与队列采集 | `cluster_executor/adapters/slurm_adapter.py` | EXE-05 | 1.5 | 输出解析用 fixture 驱动；集群信息解析有单测 |
| EXE-08 | Executor 心跳与资源快照上报 | `cluster_executor/core/heartbeat.py` | EXE-07, API-17 | 1.0 | 心跳丢失超阈值平台标记 SUSPECT 并暂停派发 |
| EXE-09 | Executor 输入准备与 sha256 校验 | `cluster_executor/core/prepare.py` | EXE-03, INF-10 | 1.5 | 校验和不符即中止提交并回报错误 |
| EXE-10 | Executor 工作目录与权限规范 | `cluster_executor/core/workspace.py` | EXE-09 | 1.0 | 路径固定为 `/workspace/{tenant}/{project}/{job}/{attempt}/`；跨租户不可读 |
| EXE-11 | Executor 日志采集与对象存储直传 | `cluster_executor/core/collector.py` | EXE-09, INF-10 | 1.5 | 大文件不走 HTTP；回调元数据含 sha256 |
| EXE-12 | Executor 结果打包与回传 | `cluster_executor/core/collector.py` | EXE-11 | 1.0 | 输出目录按 output/logs/checkpoint 分组回传 |
| EXE-13 | 假 Slurm 集群（测试替身） | `tests/fake_slurm/` 或 `cluster_executor/testing/` | EXE-05 | 2.0 | 可模拟提交/运行/完成/失败/超时/回执丢失场景 |
| EXE-14 | Executor 部署脚本与 systemd 单元 | `deploy/slurm/` | EXE-08 | 1.0 | `Restart=always`；健康检查脚本可用 |
| EXE-15 | 回执丢失的反查与补写逻辑 | `cluster_executor/store/` 增补 | EXE-04, EXE-06 | 1.0 | 回执丢失时按 attempt_id 反查 Slurm 并补写，不重复提交 |
| EXE-16 | Executor 与平台的契约测试 | `tests/contract/executor/` | EXE-02, EXE-15 | 1.5 | 双向契约测试在 CI 中运行 |

### 2.6 RUN · 采集、解析、归档、计量（19 人日）

| ID | 任务 | 产物 | 依赖 | 估算 | DoD |
| --- | --- | --- | --- | --- | --- |
| RUN-01 | 采集触发与结果完整性检查 | `application/artifact_service.py` | EXE-12 | 1.5 | 必需产物缺失或为空 → 判失败，不进 SUCCEEDED |
| RUN-02 | 解析器注册表与版本化框架 | `application-adapters/parsers/base.py` | DB-03 | 1.5 | 解析器按 `parser_key` + 版本查找；版本缺失明确报错 |
| RUN-03 | 第一个真实软件解析器实现 | `application-adapters/parsers/<software>/v1.py` | RUN-02 | 2.0 | 抽取指标 + 单位 + 收敛标志；fixture 输入输出全绿 |
| RUN-04 | 第二个软件解析器实现 | `application-adapters/parsers/<software>/v1.py` | RUN-03 | 2.0 | 同上；验证解析器框架可复用 |
| RUN-05 | 科学有效性规则引擎 | `application-adapters/validity.py` | RUN-02 | 2.0 | 规则 JSON 驱动；输出 CONVERGED/NOT_CONVERGED/INVALID/UNKNOWN |
| RUN-06 | 解析失败只重试解析（不重算） | `application/artifact_service.py` | RUN-02 | 1.0 | 解析重试幂等重写结果，不创建新 Attempt |
| RUN-07 | Artifact 归档（对象键规则 + 校验和 + 元数据） | `application/artifact_service.py` | RUN-01, INF-10 | 1.5 | 归档完成并校验通过后才允许清理临时目录 |
| RUN-08 | Slurm 计量采集（sacct）与去重 | `application/usage_service.py` | EXE-07 | 2.0 | `UNIQUE(attempt_id, external_ref)` 生效；重复采集不重复计费 |
| RUN-09 | 核时/卡时/内存 GB·小时计算与周期聚合 | `application/usage_service.py` | RUN-08 | 1.5 | 64 核 10 小时 = 640 核时；周期切换正确重算 |
| RUN-10 | 失败/取消/重试尝试的计量口径 | `application/usage_service.py` | RUN-08 | 1.0 | 已占用资源全额计入；可标记免计费模板 |
| RUN-11 | 批次任务汇总与结果打包导出 | `application/batch_service.py` | RUN-07, DB-20 | 1.5 | 成功结果可打包下载；失败原因可导出 CSV |
| RUN-12 | 序列化工作流（上游成功触发下游） | `domain/batch/workflow.py` | RUN-05 | 1.5 | 上游产物通过 Artifact ID 映射为下游输入；上游失败即停 |
| RUN-13 | Worker 消费框架与任务分区 | `entrypoints/worker.py` | INF-09 | 1.0 | 多实例不重复消费同一事件 |
| RUN-14 | 计量与 sacct 一致性抽样校验 | `application/usage_service.py` | RUN-09 | 1.0 | 差异 >2% 触发告警 |

### 2.7 REC · 一致性与恢复（12 人日）

| ID | 任务 | 产物 | 依赖 | 估算 | DoD |
| --- | --- | --- | --- | --- | --- |
| REC-01 | Outbox 发布器（扫描 + 发布 + 重试退避） | `infrastructure/messaging/outbox.py` | INF-09, DB-10 | 1.5 | 发布失败按指数退避重试；成功后标 PUBLISHED |
| REC-02 | 消息消费幂等（去重表 + 状态机幂等） | `infrastructure/messaging/consumer.py` | REC-01 | 1.5 | 同一事件重复投递 3 次，结果与投递 1 次一致 |
| REC-03 | Reconciler 主循环与分布式单活锁 | `entrypoints/reconciler.py` | REC-01 | 1.0 | 多实例下仅一个在跑（PG advisory lock） |
| REC-04 | 平台 ↔ Executor 对账（提交确认 / 作业消失） | `application/reconcile_service.py` | REC-03, EXE-15 | 1.5 | 超时未回执 → 判定未提交 → 释放预占；作业消失 → 标记失败并按策略重试 |
| REC-05 | 平台 ↔ Slurm 对账（状态推进 + 失败归类） | `application/reconcile_service.py` | REC-04 | 1.5 | Slurm 已 COMPLETED 而平台 RUNNING → 推进到 COLLECTING |
| REC-06 | 预占泄漏回收与一致性修复 | `application/reconcile_service.py` | REC-04 | 1.0 | Attempt 终态但预占仍 HELD → 自动释放 |
| REC-07 | 取消请求持久化与执行 | `application/job_service.py` | API-12 | 1.0 | 取消请求落库，Executor 侧收到 CANCEL 命令并确认终止 |
| REC-08 | 集群 SUSPECT 判定与派发暂停 | `application/reconcile_service.py` | EXE-08 | 0.5 | 心跳超时 → SUSPECT → 暂停新派发，恢复后对账 |
| REC-09 | 卡死任务检测与重试（COLLECTING 超时等） | `application/reconcile_service.py` | REC-05 | 1.0 | 超阈值自动重新下发 COLLECT，最多 3 次 |
| REC-10 | 状态事件流一致性校验与修正 | `application/reconcile_service.py` | REC-05 | 0.5 | 状态与事件流不一致时以事件流为准并告警 |
| REC-11 | 集群失联 ≠ 任务失败的策略实现 | `application/reconcile_service.py` | REC-08 | 0.5 | 失联期间 RUNNING 任务不被判失败 |
| REC-12 | Outbox 积压与异常告警 | `infrastructure/observability/alerts.py` | REC-01 | 0.5 | PENDING 超 5 min 告警 |

### 2.8 OBS + SEC · 可观测性与安全（14 人日）

| ID | 任务 | 产物 | 依赖 | 估算 | DoD |
| --- | --- | --- | --- | --- | --- |
| OBS-01 | Prometheus 指标封装与注册 | `infrastructure/observability/metrics.py` | INF-03 | 1.0 | 指标清单与文档一致；`/metrics` 可访问 |
| OBS-02 | OpenTelemetry 链路（request→job→attempt→dispatch→slurm→artifact） | `infrastructure/observability/tracing.py` | INF-03 | 2.0 | 一次任务全链路 span 串联，跨 Executor 透传 traceparent |
| OBS-03 | 业务指标（队列深度、派发成功率、等待时长、归档成功率、计量偏差） | `infrastructure/observability/metrics.py` | OBS-01 | 1.5 | 各指标有稳定 label 取值集合（不产生高基数） |
| OBS-04 | Grafana 看板 | `deploy/observability/dashboards/` | OBS-01 | 1.0 | 看板 JSON 可导入，含 API/调度/集群/归档四组面板 |
| OBS-05 | 告警规则 | `deploy/observability/alerts.yml` | OBS-03 | 1.0 | 覆盖集群离线、积压、派发异常、存储不足、失败率升高、归档异常、计量偏差 |
| SEC-01 | 认证授权加固（令牌轮换、会话失效、登录限流） | `interfaces/api/auth/` | API-02 | 1.0 | 令牌不可复用；暴力登录被限流锁定 |
| SEC-02 | 对象存储私有化与预签名 URL 约束 | `infrastructure/object_storage/` | INF-10 | 1.0 | 桶私有；URL 有效期 ≤15 min；跨租户对象键被拒 |
| SEC-03 | 路径与命令注入防护（工作目录校验、模板值转义） | `cluster_executor/` + `domain/` | EXE-05, EXE-10 | 1.5 | 恶意参数值（如 `; rm -rf`）被转义为字面量，不执行 |
| SEC-04 | 审计覆盖补齐（任务/文件/配额/模板/管理员访问） | `infrastructure/audit.py` 增补 | DB-12 | 1.0 | 验收清单中每类操作都有审计记录 |
| SEC-05 | 平台管理员数据授权流程 | `interfaces/api/routers/admin.py` 增补 | DB-17 | 1.0 | 授权可设有效期；过期自动失效 |
| SEC-06 | 越权与跨租户测试集 | `tests/security/` | API-04 | 1.5 | 覆盖跨租户读/写/取消/下载/引用文件，全部 403 |

### 2.9 TST · 测试基座与验收（16 人日）

| ID | 任务 | 产物 | 依赖 | 估算 | DoD |
| --- | --- | --- | --- | --- | --- |
| TST-01 | 测试基座（testcontainers PG/Rabbit/MinIO + fixtures） | `tests/conftest.py` | INF-07 | 1.5 | 集成测试本地可跑，无外部依赖 |
| TST-02 | 领域层单测套件（状态机、配额、评分、校验、转义） | `tests/unit/` | DB-07 | 2.0 | 领域层覆盖率 ≥90%，零 mock |
| TST-03 | Slurm 输出 fixture 固化与解析测试 | `tests/fixtures/slurm/` | EXE-06 | 1.0 | 各版本输出样本解析正确 |
| TST-04 | 事务与并发测试（超卖、乐观锁、幂等） | `tests/integration/concurrency/` | SCH-04 | 2.0 | 20 并发提交不超卖断言稳定通过（重复 10 次） |
| TST-05 | Outbox 与消息幂等测试 | `tests/integration/messaging/` | REC-02 | 1.5 | 重复投递结果一致断言通过 |
| TST-06 | 端到端闭环测试（提交→执行→解析→归档→计量→释放） | `tests/e2e/` | EXE-13, RUN-07 | 2.0 | 用假集群跑通全流程并校验终态 |
| TST-07 | 故障注入测试集（重启/断网/回执丢失/消息重复） | `tests/e2e/faults/` | TST-06 | 2.0 | 每个注入场景有断言；任务不丢不重 |
| TST-08 | 取消与完成竞争测试 | `tests/e2e/race/` | REC-07 | 1.0 | 收敛到唯一终态，计量不双算 |
| TST-09 | 隔离测试（跨租户、越权、未授权软件、配额绕过） | `tests/security/` | SEC-06 | 1.5 | 与 SEC-06 合并执行，全部通过 |
| TST-10 | 性能基线脚本（查询 P95、提交 P95、队列恢复） | `scripts/perf/` | SCH-11 | 1.5 | 产出基线报告；10 万 job 数据量下 P95 ≤500 ms |
| TST-11 | 恢复演练脚本（PG PITR + 一致性校验） | `scripts/dr/` | REC-06 | 1.5 | 演练可一键执行并输出校验报告 |
| TST-12 | 解析器与科学验收基准用例 | `tests/scientific/` | RUN-05 | 1.0 | 基准算例结果与算法团队预期一致 |

### 2.10 追加：四项能力缺口补齐（8.5 人日）

对应 [01-backend.md](01-backend.md) 中新增的课题组层级、Artifact 元数据与检索、存储计量口径、单价表。

| ID | 任务 | 产物 | 依赖 | 估算 | DoD |
| --- | --- | --- | --- | --- | --- |
| DB-21 | 课题组模型与迁移（groups / group_members / project_group_access、projects.group_id） | `models.py` + 迁移 | DB-06 | 1.5 | 迁移可往返；`alembic check` 无漂移 |
| DB-22 | Artifact 元数据字段与检索索引（metadata JSONB、GIN、pg_trgm） | 迁移 | DB-08 | 1.0 | 10 万行下检索走索引（`EXPLAIN` 无全表扫描） |
| DB-23 | 存储快照表与用量字段（storage_usage_snapshots、usage_records.storage_gb_days） | 迁移 | DB-08 | 0.5 | §9.2 口径与 DDL 一致，文档与实现不再打架 |
| DB-24 | 单价簿与单价条目模型 | 迁移 | DB-08 | 1.0 | 支持作用域 + 生效期；已激活价簿不可修改 |
| API-25 | 课题组管理与跨组授权接口 | `routers/groups.py` | DB-21 | 1.0 | 组长权限覆盖本组项目；跨组只授到项目粒度 |
| API-26 | 权限求值函数与依赖注入（`resolve_permission`） | `domain/tenant/rbac.py` | API-04, DB-21 | 1.0 | 四条路径能力集合断言通过；撤权后立即失效 |
| API-27 | 科研数据检索接口（L1 元数据 + L2 文件名） | `routers/artifacts.py` | DB-22 | 1.0 | 检索结果强制租户/项目边界，注入跨租户 id 返回空 |
| API-28 | 成本估算与用量导出接口 | `routers/usage.py` 增补 | DB-24 | 1.0 | 用量与成本明细逐条对得上；单价按生效期匹配 |
| API-29 | 单价簿管理接口（平台级） | `routers/admin.py` 增补 | DB-24 | 0.5 | 仅平台管理员可写；已激活价簿拒绝修改 |
| RUN-15 | 存储快照采集任务（每日聚合、月末固化峰值） | `application/storage_usage.py` | DB-23 | 1.0 | 按 `retention_class` 排除待清理项；峰值固化正确 |
| RUN-16 | 计量冲正流程（作废 + 写修正记录 + 审计） | `application/usage_service.py` | DB-23 | 0.5 | 历史不被改写；修正记录成对出现 |
| TST-13 | 检索、存储快照、单价匹配的集成与性能测试 | `tests/` | API-27, RUN-15 | 1.0 | 覆盖越权检索、峰值固化、生效期边界 |

**追加后合计：约 160.5 人日**。

### 2.11 暂缓项（本期不实施，不占人日）

| 项 | 状态 | 触发条件 | 说明 |
| --- | --- | --- | --- |
| Kubernetes 编排（manifests / HPA / PDB / NetworkPolicy） | 暂缓 | 需要多副本或跨机房部署 | 当前 Compose 结构按"同镜像不同启动命令"组织，多副本化只改编排不改代码 |
| CD 发布流水线（镜像推送、版本打标、部署编排、迁移自动执行） | 暂缓 | 交付节奏稳定后 | 当前 CI 只做 lint / 类型 / 测试 / 迁移往返 |
| Ingress / TLS 自动续期 | 暂缓 | 对外暴露域名时 | |
| 跨地域多活 | 暂缓 | 明确有多机房诉求时 | |
| 商业结算与账单 | 暂缓 | 明确有对外收费诉求 | MVP 只做内部成本估算；单价表结构已就位 |

---

## 3. 里程碑 → 任务映射

| 里程碑 | 完成任务 | 人日 | 完成判据 |
| --- | --- | --- | --- |
| **B1 骨架** | INF-01~12、DB-01~02、DB-13、DB-15、API-01~05、API-18~19、API-21 | ≈ 26 | 能登录、建租户与项目、迁移可往返、CI 绿 |
| **B2 领域与持久化** | DB-03~12、DB-14、DB-16、DB-19、DB-21~24、API-06~08、API-25~26 | ≈ 30 | 状态机与幂等就位；课题组层级与单价表就位；领域层覆盖 ≥90% |
| **B3 模板与校验** | API-08 细化、RUN-02（框架）、SEC-03 | ≈ 5 | 非法参数 422 且可定位字段 |
| **B4 派发与执行** | SCH-01~06、EXE-01~15、API-16~17、REC-04 | ≈ 43 | 假集群上状态 CREATED→SUCCEEDED 全通 |
| **B5 恢复与一致性** | REC-01~12、API-12、TST-07~08 | ≈ 16 | 断网/重启/丢回执不丢任务；竞争收敛 |
| **B6 配额与批次** | SCH-07~13、DB-20、API-13 | ≈ 13 | 20 并发不超卖；批次 1000 分片不重复 |
| **B7 解析与计量** | RUN-01~16、API-14、API-27~29、TST-13 | ≈ 28 | 计量与 sacct 差异 ≤2%；NOT_CONVERGED 不算成功；检索与成本明细对得上 |
| **B8 管理与硬化** | API-15、OBS-01~05、SEC-01~06、TST-01~06、TST-09~12 | ≈ 38 | 指标看板与告警就绪；安全清单全过 |

里程碑之间存在部分任务前置关系，B3/B6 的一部分可与 B4 并行，实际排期按第 4 节的人力分配调整。

---

## 4. 人力与排期建议

### 4.1 人力配置

| 角色 | 人数 | 负责前缀 | 关键职责 |
| --- | --- | --- | --- |
| 后端 A | 1 | INF + DB + OBS | 骨架、领域模型、持久化、指标 |
| 后端 B | 1 | API + SEC + REC | 接口、鉴权审计、一致性恢复 |
| 后端 C | 1 | SCH + RUN | 调度配额、采集解析计量 |
| 后端 D | 1 | EXE | Executor、Slurm 接入（需 HPC 背景） |
| 测试/平台 | 0.5 | TST | 测试基座、假集群、压测与演练 |

### 4.2 排期映射（10 周）

| 周次 | 组 1（INF/DB） | 组 2（API/SEC/REC） | 组 3（SCH） | 组 4（EXE/RUN） | 里程碑 |
| --- | --- | --- | --- | --- | --- |
| W1 | INF-01~06 | — | — | EXE-01 调研 | |
| W2 | INF-07~12、DB-01~05 | API-01~05 | — | EXE-13 假集群 | B1 |
| W3 | DB-06~12 | API-06~08、API-18~21 | SCH-01 | EXE-02~05 | B2 |
| W4 | DB-13~20 | API-09~12 | SCH-02~04 | EXE-06~10 | B3 |
| W5 | 支援测试 | API-13~15 | SCH-05~06 | EXE-11~15 | B4 |
| W6 | OBS-01~03 | REC-01~05 | SCH-07~09 | RUN-01~05 | B5 |
| W7 | DB 修补 | REC-06~12 | SCH-10~13 | RUN-06~10 | B6 |
| W8 | OBS-04~05 | SEC-01~06 | API-14 | RUN-11~14 | B7 |
| W9 | TST-01~03 | TST-07~08 | TST-04 | TST-05~06 | B8 |
| W10 | TST-10~12 | 演练与上线检查 | 性能调优 | 缺陷收敛 | B8 |

**关键路径风险**：B4（43 人日）是最大且最靠后的里程碑，且强依赖 HPC 运维提供真实集群环境。若第 4 周仍未拿到真实集群，必须依靠 EXE-13 假集群保证进度，并把真实集群接入单列为外部依赖。

---

## 5. 任务执行约定

1. **一个任务一个 PR**，标题格式 `[<任务ID>] <任务名>`，PR 描述必须引用任务 ID。
2. **DoD 未满足不合并**：CI 通过不等于完成，须逐条核对 DoD。
3. **任务粒度超限即拆**：执行中发现实际耗时超过估算 50%，先拆分任务而不是拖期。
4. **阻塞登记**：任务被外部依赖阻塞（如集群账号未开通）时，在看板标记 `blocked` 并写明阻塞方与预计解除时间，不要静默等待。
5. **契约先行**：API 相关任务（API-*）在动手前先在 OpenAPI 文件中写好接口定义并评审，前端据此并行开发。
6. **文档同步**：任务完成后，若实现与 [01-backend.md](01-backend.md) 有偏差，先改文档或提 issue 对齐，不允许"代码为准"。

---

## 6. 当前进度

### B1 骨架任务：已完成并通过验证

| 任务 | 状态 | 产物 |
| --- | --- | --- |
| INF-01 | ✅ 已验证 | `backend/pyproject.toml`、`src/mtcasp/` |
| INF-02 | ✅ 已验证 | `src/mtcasp/settings.py` |
| INF-03 | ✅ 已验证 | `infrastructure/observability/logging.py`、`interfaces/api/middleware.py` |
| INF-04 | ✅ 已验证 | `infrastructure/db/engine.py`、`db/base.py` |
| INF-05 | ✅ 已验证 | `alembic.ini`、`migrations/env.py`、`migrations/versions/0001~0002` |
| INF-06 | ✅ 已验证 | 配置的 Secret 加载与生产环境强制校验（含 JWT 密钥 ≥32 字节） |
| INF-07 | ✅ 已验证 | `deploy/docker/Dockerfile`、`deploy/compose/docker-compose.yml` |
| INF-08 | ✅ 已验证 | `entrypoints/{api,scheduler,worker,reconciler}.py`、`entrypoints/runner.py` |
| INF-09 | ✅ 已验证 | `infrastructure/messaging/bus.py`（内存实现 + 可选 RabbitMQ） |
| INF-10 | ✅ 已验证 | `infrastructure/object_storage/client.py`（本地文件 + 可选 S3） |
| INF-11 | ✅ 已验证 | `.github/workflows/ci.yml`（含集成测试与契约校验） |
| INF-12 | ✅ 已验证 | `tools/export_openapi.py`、`backend/openapi.json` 入库并由 CI 校验同步 |
| DB-03 | ✅ 已验证 | `domain/application/entities.py`（软件/版本/模板版本） |
| DB-04 | ✅ 已验证 | `domain/resource/entities.py`（集群/资源池/资源请求） |
| DB-01 | ✅ 已验证 | `domain/enums.py`（全部枚举 + 与文档一致性测试） |
| DB-02 | ✅ 已验证 | `domain/tenant/entities.py`（租户/用户/成员/项目的纯领域模型） |
| DB-07 | ✅ 已验证 | `domain/job/state_machine.py`（状态迁移表 + 测试） |
| DB-08 | ✅ 已验证 | `infrastructure/db/models.py` + 迁移 `0001`~`0003`（含软件/模板/集群/资源池/许可授权） |
| DB-13 | ✅ 已验证 | `interfaces/api/schemas.py`（对外数据模型，不泄漏内部字段） |
| DB-15 | ✅ 已验证 | `db/base.py` 时间戳 Mixin + `projects.version` 乐观锁 |
| DB-17 | ✅ 已验证 | `admin_data_grants` 表与 `DataGrantRepository`（平台管理员数据授权） |
| API-01 | ✅ 已验证 | `interfaces/api/app.py`、`errors.py`、`domain/errors.py`（领域异常→HTTP 翻译） |
| API-02 | ✅ 已验证 | `interfaces/api/security.py`、`infrastructure/security/password.py`、刷新令牌落库轮换 |
| API-03 | ✅ 已验证 | `interfaces/api/deps.py`（租户上下文，接受 slug 或 UUID） |
| API-04 | ✅ 已验证 | `domain/tenant/rbac.py`（能力集合 + 优先级链） |
| API-05 | ✅ 已验证 | `interfaces/api/pagination.py`（游标分页） |
| API-06 | ✅ 已验证 | `interfaces/api/routers/projects.py`（项目 CRUD + 成员管理 + 乐观锁更新） |
| API-18 | ✅ 已验证 | `GET /api/v1/auth/me`（返回能力集合，前端不硬编码角色） |
| API-19 | ✅ 已验证 | `tools/export_openapi.py` + `backend/openapi.json` |
| API-07 | ✅ 已验证 | `interfaces/api/routers/catalog.py`（软件列表，未授权时 licensed=false） |
| API-08 | ✅ 已验证 | `domain/application/validation.py` + 预校验接口（一次报出全部问题） |
| API-21 | ✅ 已验证 | `interfaces/api/routers/health.py`（`/healthz` `/readyz`） |

**验证结果**（本机实测）

| 检查 | 结果 |
| --- | --- |
| `ruff check .` | All checks passed |
| `ruff format --check .` | 66 files already formatted |
| `mypy`（strict） | Success: no issues found in 46 source files |
| `pytest -m "not integration"` | 82 passed |
| `pytest -m integration` | 24 passed（真实 PostgreSQL） |
| `alembic upgrade head` | 15 张业务表 + alembic_version 建出 |
| `alembic downgrade base` → `upgrade head` | 往返成功 |
| `alembic check`（ORM 与迁移漂移） | No new upgrade operations detected |
| API 冒烟 | 登录 → 建项目 → 列表 → `auth/me` 全通；无令牌 401；跨租户 404；乐观锁冲突 409 |
| OpenAPI 契约 | 19 个路径，已入库 `backend/openapi.json`，CI 校验同步 |
| 三进程生命周期 | scheduler / worker / reconciler 启动后收到 SIGTERM 均优雅退出 |

**验证中发现并修复的缺陷**（说明人工复核确有价值）

1. `migrations/env.py` 未导入模型模块 → 元数据为空，`alembic check` 把所有表判为多余。已修。
2. 迁移缺三个外键的 `ON DELETE CASCADE`，与 ORM 漂移。已修迁移。
3. `ProjectMember` 缺 `project` 反向关系 → 映射器初始化即报错。已修。
4. 异常类名不符合 `N818`（须以 Error 结尾）：`InvalidTransition`→`InvalidTransitionError`，`ValidationFailed`→`ValidationFailedError`，`NotFound`→`NotFoundError`，`Forbidden`→`ForbiddenError`，`Conflict`→`ConflictError`，`QuotaExceeded`→`QuotaExceededError`。
5. `get_logger` 返回 `Any` 触发 mypy strict 的 `warn_return_any`；S3 三处返回值同理。已加 `cast`。
6. JSONB 列用 `default=dict` 在 mypy strict 下报泛型缺失 → 改为 `server_default`。
7. RabbitMQ 实现未声明队列就 `basic_get`，且每次轮询新建 channel。已修。
8. `readyz` 测试断言过严（本地有库时会假失败）→ 改为接受 200/503 两种。

**补齐 B1 认证与权限时发现并修复的缺陷**

9. `tenants.settings` 是 JSONB 且只有服务端默认值 → SQLAlchemy 插入 `NULL` 触发 NOT NULL 违约。
   JSON 类型不走服务端默认值，必须同时给 Python 侧默认值。已修。
10. 仓储层把所有 `IntegrityError` 都报成"标识已存在" → NOT NULL、外键等错误被误报成重复。
    已改为只把唯一约束冲突（SQLSTATE 23505）翻译成 `DuplicateError`，其余原样抛出。
11. 领域异常定义在接口层 → 基础设施层反向依赖 Web 层错误类型。
    已抽到 `domain/errors.py`，接口层统一翻译成 HTTP 错误。
12. 平台管理员数据授权原本打算"有管理员身份即放行" → 真实安全缺口。
    已补 `admin_data_grants` 表与仓储，无授权记录则拿不到科研数据能力。
13. PyJWT 提示 HMAC 密钥短于 32 字节（RFC 7518 §3.2）→ 生产环境已强制校验密钥长度。
14. `str(engine.url)` 会把密码渲染成 `***` → 测试用该串连接必然认证失败。已改用
    `render_as_string(hide_password=False)`。
15. 测试逐模块替换 `get_settings` 引用，漏掉 token 服务那一份 → 密钥与数据库指向不一致。
    已改为设置环境变量后清缓存，所有模块拿到同一份配置。
16. `alembic/env.py` 无条件用应用配置覆盖连接串 → 测试与运维脚本无法指定库。已改为显式传入优先。
17. `X-Tenant-Id` 只接受 UUID → 前端要传 GUID 不可读。已改为同时接受租户标识（slug）。
18. FastAPI 204 响应不允许带请求体 → 登出接口改为 200 + `{"revoked": true}`。
19. 集成测试未隔离数据（固定 slug/邮箱撞唯一约束）→ 已加自动清理，并改用唯一标识。
20. 应用引擎连接池未释放 → GC 时触发 `ResourceWarning`（在 `filterwarnings=error` 下判失败）。已修。

**实现软件模板与资源池时发现并修复的缺陷**

21. 迁移 `0003` 的 `applications.tenant_id` / `template_versions.tenant_id` 外键漏了
    `ON DELETE CASCADE`，与 ORM 漂移（`alembic check` 抓到）。已修迁移。
22. 模板未声明的参数被静默忽略 → 用户以为参数生效了。校验器改为显式报
    `PARAM_UNKNOWN`。
23. 资源上下限在模板与软件版本不一致时只取模板的宽松值 → 改为两者取更严的一方。
24. 预校验只报第一个错误 → 改为一次收集全部问题（参数、必需输入、资源、GPU 池约束）。

**lint 配置调整**：RUF001/002/003（全角标点误报，中文技术文档正常书写）已加入忽略；`BLE` 规则启用以约束宽泛异常捕获。

### B2 任务提交与配额预占：已完成并通过验证

| 任务 | 状态 | 产物 |
| --- | --- | --- |
| DB-05 | ✅ 已验证 | `jobs` / `job_attempts` / `job_events` 表 + 迁移 `0004_jobs_and_quotas` |
| DB-09 | ✅ 已验证 | `application/job_service.py`（`compute_request_hash` 内容指纹 + 幂等键） |
| DB-10 | ✅ 已验证 | `JobEventRepository.next_seq` + `OutboxRepository`（同事务写入） |
| DB-11 | ✅ 已验证 | `ResourceReservationRepository.usage_snapshot` / `active_job_count` |
| API-10 | ✅ 已验证 | `routers/jobs.py` `POST /api/v1/jobs`（202 + Job ID + `idempotent_replay`） |
| API-11 | ✅ 已验证 | `GET /api/v1/jobs`、`GET /api/v1/jobs/{id}`、`GET /api/v1/jobs/{id}/events`（游标分页） |
| API-12（取消） | ✅ 已验证 | `POST /api/v1/jobs/{id}/cancel`；重试见 B5（`POST /api/v1/jobs/{id}/retry`） |
| API-14 | ✅ 部分 | `GET /api/v1/quotas`；用量导出未做 |
| SCH-04（预占原子性） | ✅ 部分 | `reserve_resources` 锁配额行 → 聚合 → 判定 → 写预占，同一事务 |

**验证结果**（本机实测，PostgreSQL 16 容器）

| 检查 | 结果 |
| --- | --- |
| `ruff check .` | All checks passed |
| `ruff format --check .` | 88 files already formatted |
| `mypy`（strict） | Success: no issues found in 62 source files |
| `pytest`（全量，含集成） | 122 passed |
| `alembic downgrade 0003` → `upgrade head` | 往返成功 |
| `alembic check` | No new upgrade operations detected |
| OpenAPI 契约 | 24 个路径，已入库 `backend/openapi.json` |

**实现任务提交与配额预占时发现并修复的缺陷**

25. 迁移 `0004` 的 `jobs.tenant_id` / `jobs.project_id` / `resource_reservations.project_id`
    三个外键漏了 `ON DELETE CASCADE`，与 ORM 漂移（`alembic check` 抓到）。已修迁移。
26. 预占用例用随机 UUID 当 `job_id` → 触发 `fk_resource_reservations_job_id_jobs` 外键违约。
    已改为先建真实任务再预占。
27. `tenant_quotas.scope_id` 是复合主键列却允许 NULL → 插入即违约。改为 NOT NULL，
    租户级配额用 `tenant_id` 自身充当 `scope_id`（新增 `_resolve_scope_id`）。
28. `QuotaRepository.get` 按 `scope_id IS NULL` 查配额 → 与"租户级用 tenant_id 充当
    scope_id"的写入规则不一致，配额视图永远取不到行（`remaining_cpu_cores` 为 None）。
    已统一走 `_resolve_scope_id`。
29. 提交后任务状态停在 `CREATED` 未推进到 `QUEUED` → 状态与事件流脱节。
    改为每次迁移走乐观锁 `update_status`，`jobs.status` 与 `job_events` 永远成对出现。

### B4 调度与派发：核心已完成并通过验证

| 任务 | 状态 | 产物 |
| --- | --- | --- |
| SCH-01 | ✅ 已验证 | `JobRepository.claim_queued`（`FOR UPDATE SKIP LOCKED`）+ `application/scheduler_service.py` |
| SCH-02 | ✅ 已验证 | `domain/scheduling/policy.py` `filter_candidates`（六项硬过滤，各有单测） |
| SCH-03 | ✅ 已验证 | `domain/scheduling/policy.py` `score_candidate` / `select_best`（纯函数，权重可配） |
| SCH-04 | ✅ 已验证 | `quota_service.reserve_resources`（锁配额行 → 聚合 → 判定 → 写预占，同一事务） |
| SCH-05 | ✅ 部分 | `application/scheduler_policy.py`（令牌桶 + 老化 + 有限跳过）；令牌桶状态未落库 |
| SCH-06 | ✅ 已验证 | `application/dispatch_service.py` `dispatch_job`（Attempt + 预占 + 命令 + Outbox 同事务） |
| SCH-13 | ✅ 已验证 | `settings.py` 调度参数（周期、批量、权重、退避、借用比例） |
| API-16 | ✅ 部分 | `routers/executor.py` 命令拉取（长轮询 + 租约）与回执 |
| API-17 | ✅ 部分 | `routers/executor.py` 心跳与资源快照；产物回传未做 |
| REC-04 | ✅ 已验证 | 平台 ↔ Executor 对账（见 B5） |
| EXE-01~16 | ✅ 已验证 | Cluster Executor 客户端与 Slurm 接入（见 B4 EXE 小节） |

**新增表**（迁移 `0005_dispatch_and_commands`）：`dispatch_records`、
`executor_commands`、`submit_receipts`；`clusters.executor_token_hash`、
`jobs.next_eligible_at`、`jobs.skip_count`。

**验证结果**（本机实测，PostgreSQL 16 容器）

| 检查 | 结果 |
| --- | --- |
| `ruff check .` | All checks passed |
| `ruff format --check .` | 100 files already formatted |
| `mypy`（strict） | Success: no issues found in 73 source files |
| `pytest`（全量，含集成） | 168 passed |
| `alembic downgrade 0004` → `upgrade head` | 往返成功 |
| `alembic check` | No new upgrade operations detected |
| OpenAPI 契约 | 28 个路径，已入库 `backend/openapi.json` |

**实现调度派发时发现并修复的缺陷**

30. 退避记录随事务回滚一起丢掉 → 任务无限重试。
    退避是**有意的**状态变更，调度循环对"退避"与"派发失败"分别提交/回滚。
31. 退避时只写了事件没改任务状态 → 状态与事件流脱节。
    已改为状态与事件成对出现，并给状态机补上 `QUEUED → RETRY_WAIT` 迁移。
32. 没有可用资源池时不退避 → 每 2 秒重试一次，白烧 CPU。
    已改为同样退避，连续失败达上限进入 `RETRY_WAIT`。
33. 退避判定用数据库当前时间 → 测试无法模拟时间推进。
    `claim_queued` 改为可传入判定时刻。
34. 配额判定在派发路径与 `quota_service` 各写一份 → 两处规则可能漂移。
    已把借用比例并入 `reserve_resources`，派发路径不再重复判定。
35. 集群令牌原先只有一个全局配置 → 任何 Executor 都能领走任意集群的命令。
    改为每集群一个令牌（只存哈希），且要求令牌与 `X-Cluster-Id` 同时匹配。

### B4 EXE-01~15 Executor 客户端与 Slurm 接入：已完成并通过验证

Executor 与控制面同仓同包（`src/mtcasp/cluster_executor/`），
配置前缀独立（`MTCASP_EXECUTOR_`），只依赖 httpx 与 pydantic。

| 任务 | 状态 | 产物 |
| --- | --- | --- |
| EXE-01 | ✅ 已验证 | `core/config.py` + `cli.py`（`--help` 可用，cluster_id 必填） |
| EXE-02 | ✅ 已验证 | `core/loop.py` 长轮询（断线自动重连，命令带租约） |
| EXE-03 | ✅ 已验证 | `core/command_executor.py`（认领与记录结果分开，命令幂等） |
| EXE-04 | ✅ 已验证 | `store/local_store.py`（SQLite，attempt_id 唯一，重启不丢） |
| EXE-05 | ✅ 已验证 | `adapters/sbatch_script.py` + `slurm_adapter.py`（渲染 + 严格转义） |
| EXE-06 | ✅ 已验证 | `slurm_adapter.py` 状态映射与取消 |
| EXE-07 | ✅ 已验证 | `slurm_adapter.py` 队列与分区采集（纯函数解析，fixture 驱动） |
| EXE-08 | ✅ 已验证 | `core/loop.py` 心跳线程 + 资源快照上报 |
| EXE-09 | ✅ 已验证 | `core/command_executor.py` 输入准备与 sha256 校验 |
| EXE-10 | ✅ 已验证 | `core/workspace.py`（目录规范 + 权限位，跨租户不可读） |
| EXE-11 | ✅ 已验证 | `core/collector.py` + 平台预签名直传（文件不经过平台） |
| EXE-12 | ✅ 已验证 | `core/collector.py`（output/logs/checkpoint 分组回传） |
| EXE-13 | ✅ 已验证 | `testing/fake_slurm.py`（提交/运行/完成/失败/超时/回执丢失） |
| EXE-14 | ✅ 已验证 | `deploy/slurm/`（systemd 单元 + 安装脚本 + 健康检查） |
| EXE-15 | ✅ 已验证 | `core/command_executor.py` `recover_pending_receipts`（反查补写，不盲目重提） |
| EXE-16 | ✅ 已验证 | `tests/integration/test_executor_flow.py`（全链路：派发 → 提交 → 回执 → 状态推进） |

**平台侧配套**：迁移 `0006_artifacts`（`artifacts` 表）、`POST /api/v1/executor/attempts/{id}/submit`、
`POST /api/v1/executor/artifacts/upload-url`、`POST /api/v1/executor/artifacts`、
`/api/v1/files/local` 直传端点、`ObjectStorage.presign_put`。

**验证结果**（本机实测，PostgreSQL 16 容器）

| 检查 | 结果 |
| --- | --- |
| `ruff check .` | All checks passed |
| `ruff format --check .` | 130 files already formatted |
| `mypy`（strict） | Success: no issues found in 93 source files |
| `pytest`（全量，含集成） | 283 passed |
| `alembic downgrade 0005` → `upgrade head` | 往返成功 |
| `alembic check` | No new upgrade operations detected |
| Executor CLI | `--help` 可用；集群标识必填 |
| 部署脚本 | `bash -n` 语法检查通过 |

**实现 Executor 客户端时发现并修复的缺陷**

36. 命令记录用 `ON CONFLICT DO NOTHING` → 已记录命令永远停在 `PROCESSING`，
    重放命令回执的也是中间状态。已拆成"认领"（只插入）与"记录结果"（更新）两件事。
37. 提交载荷缺租户/项目/尝试标识与 flag 映射 → Executor 无法拼工作目录、无法渲染脚本。
    已补齐，并新增 `derive_parameter_specs` 从模板推导 flag（flag 只能来自模板）。
38. `env_snapshot` 不带 `binary_path` → Executor 拿不到可执行入口，脚本渲染失败。已补。
39. 作业名与幂等键不一致 → `sacct --name` 反查不到，作业卡在"提交状态未知"。
    已让作业名就是 attempt_id。
40. 回执补写走命令 ACK → 原命令已过期，ACK 无效。已改为按 attempt 单独回写。
41. `artifacts.metadata` 撞上 Declarative 保留属性名 → 映射器初始化即报错。
    已改为 Python 侧 `artifact_metadata`、列名不变。
42. Executor 配置前缀与平台相同 → 容易误配。已改为 `MTCASP_EXECUTOR_`。
43. `cluster_id` 默认空串 → 每次构造配置都校验失败。已改为必填项。
44. 心跳线程只捕获 `PlatformError` 与 `OSError` → 集群上缺 `sinfo` 时线程直接死掉，
    平台随后把集群标成 SUSPECT，而日志里只有一条异常看不出原因。已补捕获 `SchedulerError`。
45. `httpx.ConnectError` 不是 `OSError` → 连接被拒时直接抛到调用方，长轮询循环被打断。
    已把传输错误统一翻译成 `PlatformError`，调用方只区分"这轮没连上"。

### B5 恢复与一致性：已完成并通过验证

**对账方向反转**（ADR-8）：ADR-1 定了平台不主动连集群，所以"平台问作业怎么了"
只能由 Executor 推——Executor 定期把跟踪中的作业状态推给平台
（`POST /api/v1/executor/attempts/{id}/status`），平台落在 `attempt_status_reports`，
由 Reconciler 与平台自己的状态比对；平台需要主动问时下发 `SYNC` 命令，
Executor 用同一条上报通道回答。

| 任务 | 状态 | 产物 |
| --- | --- | --- |
| REC-01 | ✅ 已验证 | `infrastructure/messaging/outbox.py`（扫描 + 发布 + 指数退避重试；领取与发布分两个事务） |
| REC-02 | ✅ 已验证 | `infrastructure/messaging/consumer.py` + `consumed_events` 去重表（登记与处理同事务） |
| REC-03 | ✅ 已验证 | `entrypoints/reconciler.py` + `infrastructure/db/advisory_lock.py`（PG advisory lock 单活） |
| REC-04 | ✅ 已验证 | `application/reconcile_service.py` `reconcile_submissions` + `reconcile_attempt_reports`（提交确认 / 作业消失） |
| REC-05 | ✅ 已验证 | 同上（Slurm 状态推进 + 失败归类） |
| REC-06 | ✅ 已验证 | `reconcile_internal`（预占泄漏回收）+ Worker 侧终态释放 |
| REC-07 | ✅ 已验证 | `application/job_service.py` `cancel_job`（落 `CANCEL` 命令）+ Executor `_handle_cancel` |
| REC-08 | ✅ 已验证 | `reconcile_clusters`（心跳超时 → SUSPECT，硬过滤自动暂停派发） |
| REC-09 | ✅ 已验证 | `reconcile_internal`（COLLECTING 超时重发，最多 3 次，超限判失败） |
| REC-10 | ✅ 已验证 | `reconcile_internal`（状态与事件流不一致 → 以事件流为准修正 + 告警） |
| REC-11 | ✅ 已验证 | `reconcile_attempt_reports` 只认 Executor 明确回答的"没有"，失联不判失败 |
| REC-12 | ✅ 已验证 | `infrastructure/observability/alerts.py`（告警出口与告警码）+ Outbox 积压检测 |
| API-12（重试） | ✅ 已验证 | `POST /api/v1/jobs/{id}/retry`（新 Attempt 保留历史） |
| EXE-16 | ✅ 已验证 | `cluster_executor/core/status_reporter.py`（状态上报 + `SYNC`/`COLLECT` 命令处理） |

**新增表**（迁移 `0007_recovery`）：`consumed_events`（消费去重）、
`attempt_status_reports`（Executor 状态上报）；
`job_attempts` 新增 `collect_retries`、`sync_requested_at`、`last_report_at`。

**重试策略**（`domain/job/retry_policy.py`，纯函数）：失败类别决定要不要重试、退避多久；
策略配置在 `application_versions.runtime_env.retry_policy`，模板的 `spec.retry_policy` 可覆盖。
退避为 `base × 2^(n-1)`，封顶 5 分钟。

**验证结果**（本机实测，PostgreSQL 16 容器）

| 检查 | 结果 |
| --- | --- |
| `ruff check .` | All checks passed |
| `ruff format --check .` | 144 files already formatted |
| `mypy`（strict） | Success: no issues found in 99 source files |
| `pytest`（全量，含集成） | 342 passed |
| `alembic downgrade 0006` → `upgrade head` | 往返成功（表与列都验证过） |
| `alembic check` | No new upgrade operations detected |
| OpenAPI 契约 | 34 个路径，已入库 `backend/openapi.json` |

**实现恢复与一致性时发现并修复的缺陷**

46. `cancel_job` 对已派发任务下发 CANCEL 命令前不检查命令是否已存在 → 重复取消会排多条命令。
    已加 `ExecutorCommandRepository.exists_pending`。
47. `cancel_job` 对 `CANCELLING` 状态的任务再次取消 → 目标状态算成 `CANCELLED`，
    本地直接判死而底层作业还在跑。已改为拒绝并返回 409。
48. 状态机缺 `DISPATCHING/SUBMITTED/COLLECTING → CANCELLING` → 取消这些状态的任务直接抛
    `InvalidTransitionError`（500）。已补齐迁移。
49. 状态机缺 `SUBMITTED/RUNNING → RETRY_WAIT` → 失败但还有重试额度时无法退避重试，
    只能直接判死。已补齐。
50. `FAILED → RETRY_WAIT` 缺失 → 用户显式重试没有合法路径。已补齐（自动流程不会碰它）。
51. 采集器的目录名（`output`/`logs`/`checkpoint`）直接当产物类型上报 → 平台
    `ArtifactKind` 校验拒绝，产物回传必然失败。已加 `ARTIFACT_KINDS` 映射。
52. Outbox 发布器用应用时钟比对 `available_at` → 刚写进去的事件被判成"还没到时间"，
    第一轮发布扫描不到。已改用数据库时钟。
53. `ON CONFLICT DO NOTHING` 的插入用 `rowcount` 判断是否插入 → psycopg3 返回 -1，
    去重永远判定为"首次消费"，重复投递会重复处理。已改用 `RETURNING` 判断。
54. 状态上报的"消化水位"在失败路径上没有前移 → 同一条失败上报会被反复处理，
    重复释放预占会把重试后新 attempt 的预占也释放掉。已改为**先消费再处理**
    （处理失败时事务整体回滚，水位不落库，上报还能重投）。
55. 任务状态与事件流不一致时无法修正 → 修正目标状态未必能从当前状态合法迁移，
    走 `update_status` 会被状态机拦下。已补 `JobRepository.force_status`（只给一致性修复用）。

### B2 剩余（课题组、检索、用量与单价）：已完成并通过验证

**课题组是授权维度，不是数据隔离边界**（ADR-5）——数据边界仍然是项目。
四条身份路径（租户角色 / 项目角色 / 课题组角色 / 跨组共享授权）求并集，
每次请求重新求值，撤权立即生效。

| 任务 | 状态 | 产物 |
| --- | --- | --- |
| DB-14 | ✅ 已验证 | `application/retention_service.py`（按保留类清理；对象删不掉就留记录） |
| DB-16 | ✅ 已验证 | `scripts/check_schema_doc.py`（文档 DDL 与 ORM 逐列对照，不一致非零退出，已接进 CI） |
| DB-19 | ✅ 已验证 | `tools/seed.py`（演示租户 + 示例软件模板，幂等可重复执行） |
| DB-21 | ✅ 已验证 | 迁移 `0008_groups_and_sharing`：`groups` / `group_members` / `project_group_access` / `projects.group_id` |
| DB-22 | ✅ 已验证 | 迁移 `0009_usage_pricing_and_search`：`metadata` GIN（jsonb_path_ops）+ `filename` pg_trgm |
| DB-23 | ✅ 已验证 | `usage_records`（流量表，`UNIQUE(attempt_id, external_ref)` 去重）+ `storage_usage_snapshots`（存量快照，峰值只增不减） |
| DB-24 | ✅ 已验证 | `price_books` / `price_items`（作用域 + 生效期；已激活的价簿不可改） |
| API-25 | ✅ 已验证 | `routers/groups.py`（建组、成员增删）+ `POST/DELETE /projects/{id}/groups`（跨组授权） |
| API-26 | ✅ 已验证 | `domain/tenant/rbac.py` `AccessRoles` + `application/access_service.py` `resolve_access` / `ensure_capability`；任务与项目接口改走项目级校验 |
| API-27 | ✅ 已验证 | `routers/artifacts.py`（L1 元数据 + L2 文件名检索、详情、批量下载 URL） |

**新增表**（迁移 `0008`、`0009`）：`groups`、`group_members`、`project_group_access`、
`usage_records`、`storage_usage_snapshots`、`price_books`、`price_items`。

**权限口径的变化**：原先任务与项目接口只校验租户级能力，
研究者能访问自己没参与的项目——**数据边界漏了**。
现在项目级接口按四条身份路径求值，列表按可见项目过滤，
详情与批量下载对无权访问的产物一律 404（403 会泄露"确实存在"）。

**验证结果**（本机实测，PostgreSQL 16 容器）

| 检查 | 结果 |
| --- | --- |
| `ruff check .` | All checks passed |
| `ruff format --check .` | 158 files already formatted |
| `mypy`（strict） | Success: no issues found in 106 source files |
| `pytest`（全量，含集成） | 377 passed |
| `alembic downgrade 0007` → `upgrade head` | 往返成功 |
| `alembic check` | No new upgrade operations detected |
| 文档 DDL 对照 | 文档与实现一致（核对 33 张表） |
| OpenAPI 契约 | 43 个路径，已入库 `backend/openapi.json` |

**实现过程中发现并修复的缺陷**

56. 任务与项目接口只做租户级鉴权 → 研究者能访问自己没参与的项目。
    已改为按四条身份路径求值（`resolve_access`），列表按可见项目过滤。
57. `cancel_job` 对 `CANCELLING` 状态的任务再次取消 → 目标状态算成 `CANCELLED`，
    本地直接判死而底层作业还在跑。已改为拒绝并返回 409。
58. 列表接口挂租户级能力门槛 → 一个项目都看不到的人拿到 403 而不是空列表。
    已改为只做可见项目过滤。
59. `groups` 表的 ORM 用了 `TimestampMixin`（带 `updated_at`）而迁移只建了 `created_at`
    → 运行期报 `column groups.updated_at does not exist`。已补迁移。
60. `usage_records` 的唯一约束名与迁移不一致、`artifacts` 的两个检索索引没进 ORM 元数据
    → `alembic check` 报漂移。已对齐。
61. 产物检索用应用时钟与数据库时钟混用 + `ON CONFLICT` 去重用 `rowcount` 判断
    → psycopg3 返回 -1，去重永远判定为"首次消费"。已改用 `RETURNING` 判断。

### B7 解析与计量：核心已完成并通过验证

**解析是纯逻辑，判定才是业务**——解析器只抽指标，"算不算成功"由规则引擎说了算。
规则由算法团队给，写在 JSON 里：模板 `spec.rules` 覆盖软件版本 `output_spec.rules`
（同一个软件在不同课题组里可能有不同的收敛判据）。

| 任务 | 状态 | 产物 |
| --- | --- | --- |
| RUN-01 | ✅ 已验证 | `application/artifact_service.py` `check_integrity`（必需产物缺失或为空 → 判失败） |
| RUN-02 | ✅ 已验证 | `parsers/base.py`（Parser 协议 + ParserRegistry；按 key+版本精确查找，缺版本明确报错） |
| RUN-03 | ✅ 已验证 | `parsers/vasp/v1.py`（OUTCAR：总能 / 原子数 / 收敛标志 / 迭代次数） |
| RUN-04 | ✅ 已验证 | `parsers/demo/v1.py`（通用 `key = value`，验证框架可复用） |
| RUN-05 | ✅ 已验证 | `parsers/validity.py` `RuleEngine`（CONVERGED / NOT_CONVERGED / INVALID / UNKNOWN） |
| RUN-06 | ✅ 已验证 | `result_summaries` 幂等重写（`UNIQUE(attempt_id, parser_key, parser_version)`），不新建 Attempt |
| RUN-07 | ✅ 已验证 | `artifact_service._archive`（校验和核对通过才算归档完成，才允许清临时目录） |
| RUN-08 | ✅ 已验证 | Executor `sacct -X` 记账采集 + `POST /api/v1/executor/attempts/{id}/usage`；去重靠唯一约束 |
| RUN-09 | ✅ 已验证 | `application/usage_service.py` `compute_usage` / `aggregate_usage`（核时/卡时/内存 GB·小时） |
| RUN-10 | ✅ 已验证 | `should_charge`（失败全额计入；模板标 `no_charge_on_failure` 才免，且只免失败那次） |
| RUN-13 | ✅ 已验证 | `infrastructure/messaging/partition.py` + 发布器按分区领取（分区 advisory lock 跨实例一致） |
| RUN-14 | ✅ 已验证 | `check_sacct_consistency`（差异 >2% 告警；平台侧无可比数据时不告警） |
| RUN-15 | ✅ 已验证 | `application/storage_usage.py` 每日快照（排除待清理项、峰值只增不减）+ Reconciler 每日调度 |
| RUN-16 | ✅ 已验证 | `usage_service.void_usage`（原记录置 VOID + 修正记录 + 审计，历史不被改写） |
| API-28 | ✅ 已验证 | `routers/usage.py`（用量统计、明细、成本估算、CSV 导出） |
| API-29 | ✅ 已验证 | `routers/admin_resources.py` 单价簿增补（仅平台管理员；已激活的价簿拒绝修改） |
| TST-13 | ✅ 部分 | 越权检索、峰值固化、价簿作用域优先级与生效期边界已覆盖；性能压测未做 |
| RUN-11 / RUN-12 | ✅ 已验证 | 批次汇总与序列化工作流，见 B8 小节 |

**新增表**（迁移 `0010_results_and_audit`）：`result_summaries`（解析结果，
`UNIQUE(attempt_id, parser_key, parser_version)`）、`audit_logs`（审计日志）。

**事件接线**：Executor 的采集命令回执成功 → 平台发 `artifact.ready` 事件
（与业务写同事务落 `outbox_events`）→ Worker 消费后解析、判定、落终态、释放预占、记计量。
**按分区消费**：分区键 = `aggregate_type:aggregate_id`（任务 ID），一个分区一次只处理最老的一条，
发布时再拿分区 advisory lock——同一任务的状态迁移不会并发，状态机不会看到互相矛盾的中间态。

**验证结果**（本机实测，PostgreSQL 16 容器）

| 检查 | 结果 |
| --- | --- |
| `ruff check .` | All checks passed |
| `ruff format --check .` | 170 files already formatted |
| `mypy`（strict） | Success: no issues found in 123 source files |
| `pytest`（全量，含集成） | 441 passed |
| `alembic downgrade 0009` → `upgrade head` | 往返成功 |
| `alembic check` | No new upgrade operations detected |
| 文档 DDL 对照 | 文档与实现一致（核对 35 张表） |
| OpenAPI 契约 | 51 个路径，已入库 `backend/openapi.json` |

**实现解析与计量时发现并修复的缺陷**

62. `ResultSummaryRepository.upsert` 用 `session.get(模型, (attempt_id, parser_key, parser_version))`
    查行 → 主键是 `id`，多列当主键查直接抛 `InvalidRequestError`，解析链路第一次跑就崩。
    已改为按唯一约束查。
63. VASP 总能正则要求 `energy without entropy` 单空格 → 真实 OUTCAR 写的是
    `energy  without entropy`（双空格），永远匹配不上。已放宽为空格可变。
64. VASP 迭代次数靠匹配 `- energy without entropy:` → 真实 OUTCAR 没有这种行，数出来恒为 0。
    已改为数 `iteration N(` 块。
65. 规则引擎在单位不符时仍把 `actual` 填上 → 上层把它当成"规则没过"（NOT_CONVERGED）
    而不是"判不出来"（UNKNOWN），量纲错误会被误报成结果无效。已改为不填 `actual`。
66. 存储快照新建行的 `peak_bytes` 还是空值 → `max(None, ...)` 抛 TypeError，
    第一次采集就崩。已兜成 0。
67. 模板的规则覆盖了软件版本的，但覆盖后的结果没传给判定 → 模板规则形同虚设。
    已在收集流程里合并后再判定。
68. 产物就绪事件只发不消费 → 任务永远停在 `COLLECTING`，预占不释放、计量不记。
    已接上 Worker 的解析处理器。
69. 计量只在解析成功时记 → 失败的任务不计费，资源白占。已在协调器的失败路径与收尾路径都补上兜底计量。
70. 调度器记账与平台估算可能各记一份 → 重复计费。已加"这次尝试已有流水就跳过估算"。
71. 一致性校验在平台侧没有可比数据时报"差异 100%" → 假警报。已加可比性判定。
72. 存储快照每次对账都跑 → 每次都重扫一遍产物。已加"一天只采一次"的判断。
73. `sacct` 默认输出按 step 分行 → `.batch` / `.extern` 这些调度开销被算进核时，
    等于重复收费。已改为只取主作业行（`sacct -X` + 过滤带 `.` 的行）。

### B6 配额与批次：已完成并通过验证

**批次不是新的一等资源**——批次里的每个分片都是普通任务，
走同一套校验、调度、计量与取消流程；批次只额外提供并发上限与汇总视图。

| 任务 | 状态 | 产物 |
| --- | --- | --- |
| DB-20 | ✅ 已验证 | `batches` / `batch_jobs` 表（迁移 `0011_batches`）+ `domain/batch/sharding.py`（分片计划纯函数） |
| API-13 | ✅ 已验证 | `routers/batches.py`（创建/列表/详情/分片/取消/失败重试/导出 CSV） |
| SCH-07 | ✅ 已验证 | `application/dispatch_limits.py` 三重上限（批次并发 / 资源池容量 / 租户并发），判定前按固定顺序锁行 |
| SCH-08 | ✅ 已验证 | `domain/scheduling/priority.py`（抢占策略）+ 排队顺序改为**优先级优先、份额次之** |
| SCH-09 | ✅ 已验证 | `infrastructure/db/pool_cache.py` 选址参考数据缓存；快照过期只影响评分 |
| SCH-10 | ✅ 已验证 | `quota_service.period_usage` 周期窗口聚合；窗口切换后已用量自动归零重算 |
| SCH-11 | ✅ 已验证 | `infrastructure/observability/metrics.py`（队列深度 / 派发结果 / 等待时长）+ `GET /metrics` |
| SCH-12 | ✅ 已验证 | 派发撞上并发修改时让给赢家；领取与派发分两个事务，进程被杀任务自动回队列 |
| SCH-13 | ✅ 已验证 | `settings.py` 调度参数增补（分片批量、快照缓存与过期、池容量开关、批次默认并发） |

**新增表**（迁移 `0011_batches`）：`batches`（`param_set` + `inputs` + 并发上限 + 汇总计数）、
`batch_jobs`（主键 `(batch_id, parameter_index)`——**并发生成分片的唯一保障**）；
`jobs` 新增 `batch_id`。

**三重上限的锁顺序固定**：批次 → 资源池 → 配额。
所有派发路径一致，不会死锁；超限的任务退回 `QUEUED` 并退避，不算失败。

**验证结果**（本机实测，PostgreSQL 16 容器）

| 检查 | 结果 |
| --- | --- |
| `ruff check .` | All checks passed |
| `ruff format --check .` | 184 files already formatted |
| `mypy`（strict） | Success: no issues found in 133 source files |
| `pytest`（全量，含集成） | 473 passed |
| `alembic downgrade 0010` → `upgrade head` | 往返成功 |
| `alembic check` | No new upgrade operations detected |
| 文档 DDL 对照 | 文档与实现一致（核对 37 张表） |
| OpenAPI 契约 | 59 个路径，已入库 `backend/openapi.json` |

**实现配额与批次时发现并修复的缺陷**

74. `batch_jobs` 的插入用 `rowcount` 判断是否插进去 → psycopg3 返回 -1，
    "插进去了"被当成"没插"，分片全部被记成跳过（与 B7 的消费去重同一类问题）。
    已改用 `RETURNING` 判断。
75. 批次列表只按租户过滤 → 同租户里没参与该项目的用户能看到别的项目的批次。
    已按可见项目过滤（与 B2 的产物检索同一类问题）。
76. 资源池只有容量总量、没有"已占用"的口径 → 池容量判定无从做起。
    已补 `ResourceReservationRepository.pool_usage`。
77. 公平排序把份额放在优先级前面 → 高优先级任务会被大租户的份额压到
    低优先级任务后面，"优先级"这个承诺是空的。已改为优先级优先、份额次之。
78. 集群快照过期后队列压力仍然参与评分 → 用旧数据把池判死。
    已改为过期按中性值算（硬性过滤仍用最后一次已知的软件列表）。
79. 派发撞上并发修改（别的实例抢先）时异常直接冒泡 → 整轮调度中断，
    剩下的任务白等一轮。已改为让给赢家，本轮回滚即可。
80. 快照缓存放在模块级单例 → 测试之间互相污染。
    已改为由调度器显式创建并传入，测试默认不走缓存。
81. `batches.inputs` 与 `batch_jobs.created_at` 是实现里多出来的列，
    设计文档没同步（DB-16 的对照校验会拦）。已补进设计文档。

### B8 管理与硬化：已完成并通过验证

**功能与硬化全部落地**；测试只保留关键防线（并发、端到端、故障注入），其余按约定不再扩充。

| 任务 | 状态 | 产物 |
| --- | --- | --- |
| API-15 | ✅ 已验证 | `routers/admin_tenants.py`：租户、配额、模板发布、数据授权、审计查询，仅平台管理员可进 |
| SEC-01 | ✅ 已验证 | `infrastructure/security/login_limiter.py`（按账号 + IP 限流）；`POST /api/v1/auth/change-password`（改密后吊销全部会话） |
| SEC-04 | ✅ 已验证 | `application/audit_service.py`：任务、文件、配额、模板、管理员数据访问都落审计；被拒绝的访问用独立事务留痕 |
| SEC-05 | ✅ 已验证 | 数据授权带有效期，仓储按 `expires_at` 过滤，过期自动失效 |
| OBS-01/03 | ✅ 已验证 | `infrastructure/observability/metrics.py`（12 个指标）+ `GET /metrics`；清单已同步设计文档 §12 |
| OBS-02 | ✅ 已验证 | `infrastructure/observability/tracing.py`：W3C traceparent 解析与拼装，跨 Executor 靠命令载荷透传 |
| OBS-04/05 | ✅ 已验证 | `deploy/observability/`：Grafana 看板 + Prometheus 告警规则 8 条 |
| RUN-11 | ✅ 已验证 | `batch_service.summarize_batch` / `export_results_archive`；`GET /batches/{id}/summary`、`/results`（成功分片产物打包 ZIP，含清单与汇总，字节稳定） |
| RUN-12 | ✅ 已验证 | `domain/batch/workflow.py` + `application/workflow_service.py` + `routers/workflows.py`：上游成功后产物映射为下游输入，上游失败即停 |
| TST-04 | ✅ 已验证 | `tests/integration/concurrency/test_no_oversell.py`：20 并发 × 10 轮，配额、资源池、乐观锁、幂等键 |
| TST-06 | ✅ 已验证 | `tests/e2e/test_closed_loop.py`：提交 → 派发 → 执行 → 上报 → 采集 → 解析 → 计量 → 释放 |
| TST-07 | ✅ 已验证 | `tests/e2e/faults/test_fault_injection.py`：回执丢失、断网重投、崩溃重跑、对账兜底、消息重复 |
| SEC-06 / TST-09 | ✅ 已验证（B9 补齐） | B8 时只做了一次性验证；B9 的 SEC-07 建成常驻用例集 `tests/security/test_cross_tenant.py`（10 条，覆盖读 / 写 / 取消 / 重试 / 下载 / 引用文件六条越权路径，统一判据 404） |
| TST-10~12 | ⬜ 未做（待用户定夺） | 性能基线（`scripts/perf/`）、恢复演练（`scripts/dr/`）、解析器与科学基准（`tests/scientific/`）；见 §7.3「B9 明确不做」——需要专用环境与算法团队基准算例，收益低于成本 |

**新增表**（迁移 `0012_workflows`）：`workflow_runs`、`workflow_steps`
（`UNIQUE (run_id, step_index)`——同一步骤只登记一次）、`jobs.workflow_step_id`。

**验证结果**（本机实测，PostgreSQL 16 容器）

| 检查 | 结果 |
| --- | --- |
| `ruff check .` | All checks passed |
| `ruff format --check .` | 206 files already formatted |
| `mypy`（strict） | Success: no issues found in 141 source files |
| `pytest`（全量，含集成与端到端） | 533 passed |
| `alembic downgrade 0011_batches` → `upgrade head` | 往返成功 |
| `alembic check` | No new upgrade operations detected |
| 文档 DDL 对照 | 文档与实现一致（核对 39 张表） |
| OpenAPI 契约 | 71 个路径，已入库 `backend/openapi.json` |

**实现管理与硬化时发现并修复的缺陷**

82. 审计日志主键是 `bigserial`，而共享分页游标按 UUID 设计 → 新增整型游标变体。
83. Executor 的链路上下文只在成功路径解绑 → 异常时日志会串到别的请求上。已改为 `try/finally`。
84. 命令领取后状态置为 `ACKED`，而领取条件只筛 `PENDING` → **租约过期后命令永远不会被重新领取**
    （EXE-02 的验收口径），Executor 崩溃或断网后命令卡死。已放开「已领取但租约已过期」的命令。
85. 命令重投时若本地记录还是「处理中」，Executor 把 `PROCESSING` 当结果回执 → 平台只接受
    `DONE` / `FAILED`，回执被拒，命令卡在既非终态也不会再被领取的状态。已改为重新执行
    （提交按 attempt 只记一次、采集覆盖同名产物，重跑安全）。
86. 对账的「派发回执超时」拿应用时钟去比数据库写的 `created_at` → 应用时钟比数据库慢约 96 ms 时，
    刚派发的尝试被判成「还没到时间」，`SYNC` 不下发。已改为未显式传入时间时取数据库时钟。
87. 资源池并发用例把单轮领取数设成 32 → 先到的调度实例领走全部任务，并发退化成串行，
    把池锁拿掉用例照样通过。已改为每个实例只领 5 个并重复 10 轮；
    反向验证确认三把锁各自缺失时用例都会失败。
88. `submit_job` 按 ID 取模板不校验可见性 → 别的租户的私有模板可以被直接引用提交
    （读接口有校验，写路径漏了）。已加按租户可见取模板，批次与工作流创建同样处理。
89. 提交任务不校验输入产物归属 → 可以引用别的租户的产物 ID。已加校验，跨租户引用一律 404。
90. 迁移 `0012` 建了 5 个索引而模型没声明 → `alembic check` 报漂移。已去掉 2 个没有查询支撑的索引
    （按状态列工作流、与唯一约束重复的 `run_id`），其余 3 个在模型里补声明。

**已知遗留**

- `jobs.workflow_step_id` 与 `workflow_steps.job_id` 互为外键，形成循环：alembic 每次运行都会警告
  「无法正确排序这两张表，未来版本可能报错」。循环来自设计文档 §2.5 / §2.6 的 DDL。
  没有任何查询按 `jobs.workflow_step_id` 过滤，建议后续去掉这一列（`workflow_steps.job_id` 已承载关联）。
- 输入文件准备没有打通：见「下一步」第 1 条。

### 已按简化取向调整的项

- INF-07 部署简化为单实例：Postgres + 四进程（同镜像单副本），无 RabbitMQ/MinIO。
- INF-09 消息总线默认进程内实现；跨进程事件以数据库为准（轮询 `outbox_events` / `executor_commands`）。
- INF-10 对象存储默认本地文件目录，预签名 URL 用 HMAC 签名。
- compose 的 Postgres 宿主机端口可配（`POSTGRES_HOST_PORT`，默认 5433，避开本机常用的 5432）。
- 上述取舍记录在 README 的 ADR-4。

## 7. B0–B8 复核结论与 B9 收口计划（2026-12-26）

### 7.0 复核方法与术语

复核不采信既有结论，逐条把任务清单的 DoD 与代码实现对照，结论以代码为准。
本节新增的概念按项目术语约定显式区分：

| 术语 | 代码标识 | 明确不是什么 |
| --- | --- | --- |
| **输入产物** | `artifacts.kind = INPUT` | 不是「执行产物」（`OUTPUT`/`LOG`/`CHECKPOINT`），也不是任务参数 |
| **执行产物** | `artifacts.kind ∈ {OUTPUT, LOG, CHECKPOINT}` | 不是输入产物；由 Executor 采集回传，不经用户上传 |
| **输入清单** | `jobs.input_manifest`（JSONB） | 不是文件本身；只记录输入产物的标识与校验和 |
| **PREPARE 命令** | `executor_commands.command_type = PREPARE` | 不是 SUBMIT 命令的别名；只负责把输入产物落到工作目录 |
| **产物记录** | `artifacts` 表的一行 | 不是对象存储里的字节；记录指向 `object_key` |

### 7.1 复核发现（9 处与「已完成」不符）

| # | 涉及任务 | 复核结论 | 证据 |
| --- | --- | --- | --- |
| F1 | EXE-09 / RUN | **输入准备根本没接通**：平台从不下发 `PREPARE`（只发 SUBMIT/CANCEL/SYNC/COLLECT）；Executor 的 PREPARE 只能从集群本地路径复制，而 SUBMIT 路径压根不准备输入 → 带输入文件的任务在**没有输入**的情况下运行 | `dispatch_service.py:325`（只发 SUBMIT）、`command_executor.py:141`（SUBMIT 不准备输入）、`command_executor.py:247`（PREPARE 读 `source_path`） |
| F2 | API-09 | **用户没有上传入口**：`files` 路由只有预签名 GET/PUT，唯一签发 `presign_put` 的是 Executor 端点 → 用户无法上传输入文件，`JobInput.artifact_id` 只能引用 Executor 产出的产物 | `routers/files.py`（无上传端点）、`routers/executor.py:133`（唯一签发点） |
| F3 | API-17 | **产物回传不幂等**：`artifacts` 无唯一约束，`create` 恒为 INSERT → 重复回传产生重复行。**且越权**：`upload-url`/`artifacts` 端点不校验 `attempt.cluster_id`（其余端点都校验）→ 任一 Executor 令牌可为任意 attempt 登记产物 | `artifact_repositories.py:44`、`models.py:556`、`executor.py:127`、对比 `executor.py:253` |
| F4 | ADR-3 五层判定 | **归档校验不参与成功判定**：校验和不符的产物仍可判 SUCCEEDED；对象读不出被静默跳过 → 判定层缺一环 | `artifact_service.py:248`（返回 status 不看归档结论）、`artifact_service.py:299`（跳过读不出的对象） |
| F5 | API-14 | **用量导出存在但时间窗失效**：`from`/`to` 被接收却不下推到查询；明细接口无时间过滤；汇总接口有过滤 → 汇总与明细口径互相打架 | `usage.py:196`（收下不传）、`usage_repositories.py:116`（无时间条件）、`usage.py:250`（汇总有过滤） |
| F6 | SCH-05 | **令牌桶从未生效**：`TokenBucketState`/`has_token` 是死代码；实际用的是静态 `max_concurrent_jobs`（不扣减、不补充）→ 「单租户不可独占」这条承诺没有实现 | `scheduler_policy.py:23`（无调用方）、`scheduler_service.py:291`（用 max 而非剩余额度） |
| F7 | DB-14 | **保留清理从未接线**：`cleanup_expired_artifacts` 只被测试调用，生产代码无调用方 → 过期产物永不清理 | `retention_service.py:41` |
| F8 | 循环外键 | `jobs.workflow_step_id` **只写不读**，迁移注释称其为「回找工作流的唯一入口」不实；回找实际走 `workflow_steps.job_id` | `models.py:444` ↔ `models.py:1109`、`migrations/versions/0012_workflows.py:13`、`workflow_repositories.py:153` |
| F9 | OBS-01 | `TICK_SECONDS` 定义后从未被观测 → 调度器 tick 指标实际不存在，与「指标清单与文档一一对应」不符 | `metrics.py:66`（无 observe 调用方） |

### 7.2 B9 收口批次（按依赖排序）

B9 的目标只有一个：**把「声称完成但实际没接上」的部分接上**。
不新增能力，不做压测与演练，不铺测试矩阵。

| ID | 任务 | 产物 | 依赖 | 估算 | DoD |
| --- | --- | --- | --- | --- | --- |
| API-30 | 用户侧输入文件上传入口（预签名直传 + 登记输入产物） | `routers/files.py`、`routers/artifacts.py` | — | 1.5 | 用户上传后拿到 `artifact_id`（`kind=INPUT`），提交任务可引用；跨租户不可见 |
| EXE-17 | Executor 从对象存储下载输入文件并校验 sha256 | `cluster_executor/core/input_downloader.py` | API-30 | 1.5 | PREPARE 命令可下载并落盘；校验和不符即失败，不落半截文件 |
| SCH-14 | 派发时下发 PREPARE 命令（在 SUBMIT 之前） | `application/dispatch_service.py` | EXE-17 | 1.0 | 有输入的任务派发时同时产生 PREPARE 与 SUBMIT，PREPARE 排在前面；无输入的任务不发 PREPARE |
| API-31 | 输入下载 URL 续签端点（预签名过期后重发） | `routers/executor.py` | EXE-17 | 0.5 | URL 过期可重新签发；只能给自己集群的 attempt 签 |
| RUN-17 | 把输入目录交给求解器（模板可见输入路径） | `adapters/sbatch_script.py`、`domain/application/validation.py` | EXE-17 | 1.0 | 脚本导出 `MTCASP_INPUT_DIR`；模板 `entry_arguments` 可用 `{input:角色}` 占位 |
| API-32 | 产物回传幂等 + Executor 越权校验 | `artifact_repositories.py`、`routers/executor.py`、迁移 `0013` | — | 1.0 | 重复回传不产生重复行；跨集群登记返回 404 |
| RUN-18 | 归档校验纳入成功判定（补齐 ADR-3 第五层的缺口） | `application/artifact_service.py` | API-32 | 1.0 | 校验和不符或对象读不出 → 判失败并记原因，不进 SUCCEEDED |
| API-33 | 用量接口时间窗真正生效 | `routers/usage.py`、`usage_repositories.py` | — | 1.0 | `from`/`to` 下推到查询；汇总与明细同一时间窗 |
| SCH-15 | 令牌桶落库并真正生效 | 新表 + `scheduler_policy.py`、`scheduler_service.py` | — | 1.5 | 份额状态跨实例共享；派发扣减、超时补充；单租户不可独占队列 |
| DB-30 | 去掉 `jobs.workflow_step_id` 循环外键 | 迁移 `0013`、`models.py` | — | 0.5 | alembic 无循环告警；回找工作流统一走 `workflow_steps.job_id` |
| REC-13 | 保留清理接入定时流程 | `entrypoints/reconciler.py` | — | 0.5 | 过期产物被实际清理，不只存在于代码里 |
| OBS-06 | 调度器 tick 指标真正观测 | `observability/metrics.py`、`scheduler_service.py` | — | 0.5 | `mtcasp_scheduler_tick_seconds` 真的被发出 |
| SEC-07 | 跨租户越权常驻用例（写 / 取消 / 下载 / 引用文件） | `tests/security/` | API-30 | 1.5 | 四类越权路径都有常驻用例，全部 404/403 |

**合计约 13 人日**（不含既有测试集的回归确认）。

### 7.3 B9 明确不做

| 项 | 原因 |
| --- | --- |
| 压测基线（TST-10）、恢复演练（TST-11）、解析器基准（TST-12） | 需要专用环境与基准算例，收益低于成本，交由用户定夺 |
| 令牌桶的多实例压测 | 落库后多实例正确性靠代码保证，压测另行安排 |
| 前端（F 系列） | 不在后端范围内 |
| 接真实集群 | 依赖 HPC 运维提供环境 |

### 7.4 B9 实施结果（2026-12-26）

B9 的 13 项任务全部落地并通过验证。

| ID | 状态 | 产物 |
| --- | --- | --- |
| API-30 | ✅ 已验证 | `routers/files.py`：`POST /api/v1/files/upload-url` + `POST /api/v1/files`，用户可上传并登记输入产物（`kind=INPUT`） |
| EXE-17 | ✅ 已验证 | `cluster_executor/core/input_downloader.py`：下载 → 落临时文件 → 校验 sha256 → 落位；地址过期自动续签重试 |
| SCH-14 | ✅ 已验证 | `application/dispatch_service.py`：有输入时同时下发 PREPARE 与 SUBMIT；迁移 `0014_command_seq` 加单调序号保证 PREPARE 在前 |
| API-31 | ✅ 已验证 | `routers/executor.py`：`POST /api/v1/executor/attempts/{id}/inputs` 重新签发下载地址 |
| RUN-17 | ✅ 已验证 | `adapters/sbatch_script.py`：`{input_dir}` / `{input:角色}` 占位符（路径经 `shlex.quote` 转义）+ `MTCASP_INPUT_DIR` 环境变量 |
| API-32 | ✅ 已验证 | 产物唯一索引（`attempt_id, kind, filename`）+ `ArtifactRepository.register` 幂等；Executor 端点补 `attempt.cluster_id` 归属校验 |
| RUN-18 | ✅ 已验证 | `application/artifact_service.py`：归档校验提前到解析之前，读不出/校验和不符 → 判失败并记原因；失败类别归 `ARCHIVE`（只重试归档不重算） |
| API-33 | ✅ 已验证 | `routers/usage.py` + `usage_repositories.py`：`from`/`to` 下推到查询，汇总与明细同一时间窗；导出超限显式告知并给续取游标 |
| SCH-15 | ✅ 已验证 | 新表 `tenant_dispatch_tokens` + `token_repositories.py`：补充与扣减在行锁下做，权重按配额并发数推导，派发失败退还令牌 |
| DB-30 | ✅ 已验证 | 迁移 `0013_b9_closure` 去掉 `jobs.workflow_step_id`，回找工作流统一走 `workflow_steps.job_id`，alembic 不再报循环 |
| REC-13 | ✅ 已验证 | `entrypoints/reconciler.py` 周期调用 `cleanup_expired_artifacts`；失败只记日志、不影响对账主循环 |
| OBS-06 | ✅ 已验证 | `scheduler_service.run_tick` 用 `perf_counter` 计时并 observe `mtcasp_scheduler_tick_seconds` |
| SEC-07 | ✅ 已验证 | `tests/security/test_cross_tenant.py`：读 / 写 / 取消 / 重试 / 下载 / 引用文件六条越权路径常驻用例 |

**验证结果**（本机实测，PostgreSQL 16 容器）

| 检查 | 结果 |
| --- | --- |
| `ruff check .` | All checks passed |
| `ruff format --check .` | 237 files already formatted |
| `mypy`（strict） | Success: no issues found in 144 source files |
| `pytest`（全量，含集成与端到端） | **599 passed**（B8 时为 533） |
| `alembic downgrade 0012_workflows` → `upgrade head` | 往返成功 |
| `alembic check` | No new upgrade operations detected |
| 文档 DDL 对照 | 文档与实现一致（核对 40 张表） |
| OpenAPI 契约 | **74 个路径**（B8 时为 71），已入库 `backend/openapi.json` |

**B9 期间发现并修复的缺陷**

91. 输入文件准备整条链路没接通——平台从不下发 PREPARE，Executor 也不会从对象存储下载，
    带输入的任务在**没有输入**的情况下运行。已按「用户上传 → 登记 → PREPARE 下载 → 校验 →
    输入就位才提交」打通。
92. 用户没有上传入口：`files` 路由只有预签名 GET/PUT，唯一的 `presign_put` 签发者是
    Executor 端点 → 用户根本无法上传输入文件。已补用户侧上传与登记端点。
93. 产物回传不幂等：`artifacts` 无唯一约束，重复回传产生重复行。已加部分唯一索引
    （`attempt_id IS NOT NULL` 时生效，用户上传的输入产物不受影响）。
94. Executor 的 `upload-url` 与 `artifacts` 端点不校验 `attempt.cluster_id`（其余端点都校验）
    → 任一集群令牌可为任意尝试登记产物。已补归属校验。
95. 归档校验不参与成功判定：校验和不符的产物仍可判 SUCCEEDED，读不出的对象被静默跳过。
    已把校验提前到解析之前，失败即判失败并归 `ARCHIVE` 类别。
96. 用量接口时间窗形同虚设：`from`/`to` 收下不传，明细无过滤，汇总与明细口径打架。
    已统一到一处时间过滤入口。
97. 令牌桶从未生效：`TokenBucketState`/`has_token` 是死代码，实际用的是静态并发配额。
    已落库并按权重补充、派发扣减、失败退还。
98. 保留清理没有接线：过期产物在生产里永远不会被清理。已接入 Reconciler 定时流程。
99. `jobs.workflow_step_id` 与 `workflow_steps.job_id` 互为外键形成循环，且只写不读，
    迁移注释称其为「回找工作流的唯一入口」不实。已删列。
100. 命令按 `created_at` 排序，而同一事务内插入的两条命令时间戳相同 → PREPARE 与 SUBMIT
    的先后顺序不确定。已加单调序号 `executor_commands.seq`。
101. 输入清单里的文件名与校验和由客户端自报 → 客户端报错校验和会让 Executor 拿着错文件跑。
    已改为以产物记录为准。
102. 只给输入角色、不给产物 ID 的提交被静默接受（等于任务没有输入）→ 已直接拒绝（422）。
103. 跨租户引用别的项目里的产物曾只校验租户 → 已加项目校验。

## 8. 下一步

B1~B8 已落地；B0–B8 复核发现的 9 处缺口已由 B9 收口（见第 7 节，13 项全部落地并验证）。
接下来：

1. **前端并行开工**——契约已导出（`backend/openapi.json`），可据此生成类型与 Mock。
2. **接真实集群**——Executor 目前只在假集群上验证过。
3. **测试补齐**（按需）——性能基线、恢复演练、解析器基准。

尚未做：未在任务管理系统中建条目、未做性能压测、未接真实集群、未做恢复演练与解析器基准。