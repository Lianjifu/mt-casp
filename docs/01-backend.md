# 后端设计方案

面向多租户算力与作业调度运营平台。模块化单体 + 独立 Scheduler / Worker / Reconciler + 独立 Cluster Executor。

> **术语**：本文中 "Executor" 均指部署在集群侧的 **Cluster Executor（集群执行代理）**，与外部 "AI 编排客户端" 是完全不同的东西，命名约定见 [README 术语表](../README.md#零术语表避免歧义代码与文档统一使用)。
> **已确认决策**：本文遵循 README 第 1.1 节的三项 ADR —— ADR-1（Executor 出站长轮询 + 数据库命令队列）、ADR-2（配额预占与检查同事务 + `FOR UPDATE`）、ADR-3（成功判定五层模型）。相关章节：第 5.1 / 5.2 / 6.4 / 8 节。

---

## 1. 工程结构

单仓库（monorepo），后端与前端、Executor 同仓：

```
mt-casp/
├── backend/
│   ├── pyproject.toml            # 单一依赖清单 + uv/poetry 锁定
│   ├── alembic.ini
│   ├── migrations/               # Alembic 版本化迁移
│   ├── src/
│   │   └── mtcasp/
│   │       ├── domain/           # 纯领域：实体、枚举、状态机、值对象、策略接口
│   │       │   ├── job/          #   job.py, attempt.py, state_machine.py, events.py
│   │       │   ├── resource/     #   cluster.py, pool.py, quota.py, request.py
│   │       │   ├── tenant/       #   tenant.py, membership.py, rbac.py
│   │       │   ├── application/  #   software.py, template.py, parser.py
│   │       │   ├── batch/        #   batch.py, workflow.py
│   │       │   └── artifact/     #   artifact.py, usage.py
│   │       ├── application/      # 用例层（用例 = 一个事务边界）
│   │       │   ├── job_service.py, dispatch_service.py, batch_service.py
│   │       │   ├── quota_service.py, artifact_service.py, usage_service.py
│   │       │   ├── template_service.py, tenant_service.py
│   │       ├── infrastructure/
│   │       │   ├── db/           # engine, session, base, repositories
│   │       │   ├── messaging/    # outbox publisher, rabbitmq consumer, bus.py
│   │       │   ├── object_storage/ # s3 client, multipart, checksum
│   │       │   ├── slurm/        # sbatch/squeue/sacct/scancel 封装 + 解析
│   │       │   └── observability/ # logging, tracing, metrics
│   │       ├── interfaces/
│   │       │   ├── api/          # routers, schemas(pydantic), deps, errors, pagination
│   │       │   └── executor_api/   # 供 Cluster Executor 调用的接口
│   │       ├── entrypoints/     # api.py / scheduler.py / worker.py / reconciler.py
│   │       └── settings.py      # pydantic-settings
│   ├── cluster_executor/            # 独立可分发包（也在本仓库）
│   │   ├── core/                # heartbeat, executor, collector, spooler
│   │   ├── adapters/            # base.py, slurm_adapter.py, (future) pbs_adapter.py
│   │   └── store/               # 本地持久化提交记录（sqlite），防回执丢失
│   └── tests/
│       ├── unit/  integration/  contract/  e2e/
├── frontend/                     # 见 docs/02-frontend.md
├── deploy/
│   ├── docker/                   # Dockerfile × 4（api/scheduler/worker/reconciler）+ executor
│   ├── compose/                  # 本地开发：pg + rabbit + minio
│   ├── k8s/                      # manifests, hpa, pdb, ingress
│   └── slurm/                    # executor 部署脚本、spack/环境模块说明
└── docs/
```

**分层规则（强制）**

- `domain/` 不 import 任何框架，只含纯逻辑与 Protocol 接口；单元测试零 mock。
- `application/` 编排领域对象与仓储，一个公开方法 = 一个事务边界。
- `infrastructure/` 实现 domain 定义的 Protocol（如 `ObjectStorage`、`SchedulerBackend`、`EventBus`）。
- `interfaces/` 只做协议转换（HTTP ↔ 用例），不写业务分支。

**技术栈**

| 项 | 选型 | 版本 |
| --- | --- | --- |
| 语言 | Python | 3.12 |
| Web | FastAPI + Uvicorn | 0.115 / 0.32 |
| ORM | SQLAlchemy 2.0 (Mapped[]) + psycopg3 | 2.0.36 / 3.2 |
| 迁移 | Alembic | 1.14 |
| 校验 | Pydantic v2 | 2.9 |
| 消息 | aio-pika（RabbitMQ） | 9.4 |
| 对象存储 | boto3 | 1.35 |
| 测试 | pytest + pytest-asyncio + testcontainers | 8.3 |
| 观测 | OpenTelemetry SDK + prometheus-client | — |
| Cluster Executor | httpx + pydantic | — |

---

## 2. 数据库设计（PostgreSQL 16）

所有表带 `created_at` / `updated_at`；多租户表首列 `tenant_id`，并在仓储层强制 `WHERE tenant_id = :ctx.tenant_id`（不允许无租户上下文的查询，代码评审红线）。

### 2.1 租户与权限

```sql
CREATE TABLE tenants (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  slug          text NOT NULL UNIQUE,
  name          text NOT NULL,
  status        text NOT NULL DEFAULT 'ACTIVE',   -- ACTIVE/SUSPENDED
  settings      jsonb NOT NULL DEFAULT '{}',
  created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE users (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  email         citext NOT NULL UNIQUE,
  display_name  text NOT NULL,
  password_hash text,                 -- 走外部 IdP 时为 NULL
  mfa_enabled   boolean NOT NULL DEFAULT false,
  is_platform_admin boolean NOT NULL DEFAULT false,
  status        text NOT NULL DEFAULT 'ACTIVE',
  created_at    timestamptz NOT NULL DEFAULT now()
);

-- 用户在租户内的身份
CREATE TABLE memberships (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES tenants(id),
  user_id       uuid NOT NULL REFERENCES users(id),
  role          text NOT NULL,        -- TENANT_ADMIN | RESEARCHER | AUDITOR
  status        text NOT NULL DEFAULT 'ACTIVE',
  created_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, user_id)
);

-- 平台管理员对科研数据的独立授权（越权访问需单独授权 + 审计）
CREATE TABLE admin_data_grants (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  admin_user_id uuid NOT NULL REFERENCES users(id),
  tenant_id     uuid NOT NULL REFERENCES tenants(id),
  scope         text NOT NULL DEFAULT 'READ',  -- READ | WRITE
  granted_by    uuid NOT NULL REFERENCES users(id),
  expires_at    timestamptz,
  created_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (admin_user_id, tenant_id, scope)
);

CREATE TABLE projects (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES tenants(id),
  slug          text NOT NULL,
  name          text NOT NULL,
  description   text,
  owner_user_id uuid NOT NULL REFERENCES users(id),
  status        text NOT NULL DEFAULT 'ACTIVE',
  created_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, slug)
);

CREATE TABLE project_members (
  project_id    uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  user_id       uuid NOT NULL REFERENCES users(id),
  role          text NOT NULL,        -- PROJECT_ADMIN | RESEARCHER | VIEWER
  created_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (project_id, user_id)
);
```

角色矩阵（后端 `domain/tenant/rbac.py` 中以常量表固化，前端同表镜像）：

| 角色 | 作用域 | 能力 |
| --- | --- | --- |
| PLATFORM_ADMIN | 全局 | 租户/集群/模板/配额管理；科研数据需 `admin_data_grants` |
| TENANT_ADMIN | 租户 | 项目管理、成员、配额申请、软件授权、用量 |
| PROJECT_ADMIN | 项目 | 项目内任务/批次/文件管理、模板可见性 |
| RESEARCHER | 项目 | 提交/取消/重试任务、创建批次、下载授权文件 |
| AUDITOR | 租户 | 只读 + 审计日志 |
| VIEWER | 项目 | 只读 |
| SERVICE_CLIENT | 服务 | 机器对机器调用（AI 编排客户端等），凭据独立签发，不继承任何租户管理员权限 |
| EXECUTOR | 服务 | Cluster Executor 接入，仅可访问 `/api/v1/executor/*`，凭据绑定集群并可轮换 |

### 2.2 软件与模板

```sql
CREATE TABLE applications (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid REFERENCES tenants(id),  -- NULL = 平台级公共软件
  slug          text NOT NULL,
  name          text NOT NULL,
  category      text NOT NULL,        -- DFT | MD | OPTIMIZATION | POST_PROCESS
  vendor        text,
  license_type  text NOT NULL,        -- INTERNAL | COMMERCIAL | OPEN_SOURCE
  license_note  text,
  is_active     boolean NOT NULL DEFAULT true,
  created_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (COALESCE(tenant_id,'00000000-0000-0000-0000-000000000000'::uuid), slug)
);

CREATE TABLE application_versions (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  application_id uuid NOT NULL REFERENCES applications(id),
  version       text NOT NULL,
  container_image text,               -- 容器化运行时镜像（可选）
  module_name   text,                 -- 环境模块/HPC module
  binary_path   text,
  runtime_env   jsonb NOT NULL DEFAULT '{}',   -- {"OMP_NUM_THREADS":"auto",...}
  input_schema  jsonb NOT NULL,       -- JSON Schema：参数与文件定义
  output_spec   jsonb NOT NULL,       -- 期望产物、类型、是否必需
  parser_key    text,                 -- 指向解析器版本
  resource_bounds jsonb NOT NULL,     -- {"cpu_min":1,"cpu_max":256,"mem_min_mb":4096,...}
  is_active     boolean NOT NULL DEFAULT true,
  created_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (application_id, version)
);

CREATE TABLE template_versions (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid REFERENCES tenants(id),
  application_version_id uuid NOT NULL REFERENCES application_versions(id),
  name          text NOT NULL,
  version       integer NOT NULL,
  spec          jsonb NOT NULL,       -- 参数 schema / 校验 / 默认值
  resource_policy jsonb NOT NULL,     -- 允许的资源范围、超时、节点约束
  is_active     boolean NOT NULL DEFAULT true,
  created_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (application_version_id, name, version)
);
```

模板与软件版本**不可变**：已发布行不可 UPDATE 业务字段，任何修改都新建版本（`version+1`）。任务只引用 `template_version_id` / `application_version_id` 快照。

### 2.3 集群与资源

```sql
CREATE TABLE clusters (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  slug          text NOT NULL UNIQUE,
  name          text NOT NULL,
  status        text NOT NULL DEFAULT 'UNKNOWN', -- HEALTHY|SUSPECT|DOWN|DISABLED
  sched_type    text NOT NULL DEFAULT 'SLURM',
  controller    text NOT NULL,        -- ssh 别名/主机
  workspace_root text NOT NULL,       -- /workspace
  storage_mounts jsonb NOT NULL DEFAULT '[]',
  executor_token_hash text,
  last_heartbeat_at timestamptz,
  version       integer NOT NULL DEFAULT 1,   -- 乐观锁
  created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE resource_pools (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  cluster_id    uuid NOT NULL REFERENCES clusters(id),
  slug          text NOT NULL,
  name          text NOT NULL,
  partition     text NOT NULL,        -- 映射 Slurm partition
  pool_type     text NOT NULL,        -- CPU | GPU | HIGH_MEM | DEDICATED
  gpu_type      text,
  total_cpu     integer NOT NULL DEFAULT 0,
  total_mem_mb  bigint  NOT NULL DEFAULT 0,
  total_gpu     integer NOT NULL DEFAULT 0,
  weight        integer NOT NULL DEFAULT 100,  -- 评分用权重
  tenant_allowlist uuid[],            -- 空 = 全租户可用
  created_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (cluster_id, slug)
);

CREATE TABLE cluster_snapshots (        -- Executor 上报的资源快照（仅供选址参考）
  cluster_id    uuid NOT NULL REFERENCES clusters(id),
  captured_at   timestamptz NOT NULL DEFAULT now(),
  payload       jsonb NOT NULL,
  PRIMARY KEY (cluster_id, captured_at)
);
```

### 2.4 配额与预占

```sql
CREATE TABLE tenant_quotas (
  tenant_id     uuid NOT NULL REFERENCES tenants(id),
  scope_type    text NOT NULL,          -- TENANT | POOL | PROJECT
  scope_id      uuid,                   -- pool_id / project_id，NULL 表示租户级
  max_concurrent_jobs integer NOT NULL DEFAULT 10,
  max_cpu_cores integer NOT NULL DEFAULT 0,       -- 0 = 不限
  max_gpu_count integer NOT NULL DEFAULT 0,
  max_mem_mb    bigint NOT NULL DEFAULT 0,
  max_storage_mb bigint NOT NULL DEFAULT 0,
  max_core_hours_period numeric NOT NULL DEFAULT 0,
  period_start  date,                   -- 周期配额窗口
  period_end    date,
  updated_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, scope_type, scope_id)
);

-- 配额预占：调度派发前原子写入，作业确认终止后释放
CREATE TABLE resource_reservations (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES tenants(id),
  project_id    uuid NOT NULL REFERENCES projects(id),
  pool_id       uuid NOT NULL REFERENCES resource_pools(id),
  job_id        uuid NOT NULL REFERENCES jobs(id),
  attempt_id    uuid,                   -- 派发后回填
  cpu_cores     integer NOT NULL,
  mem_mb        bigint NOT NULL,
  gpu_count     integer NOT NULL DEFAULT 0,
  status        text NOT NULL DEFAULT 'HELD',  -- HELD|ACTIVE|RELEASED
  reserved_at   timestamptz NOT NULL DEFAULT now(),
  released_at   timestamptz
);
CREATE INDEX ON resource_reservations (tenant_id, status);
CREATE INDEX ON resource_reservations (job_id);
CREATE UNIQUE INDEX ON resource_reservations (attempt_id) WHERE attempt_id IS NOT NULL;
```

**预占不释放的条件**：作业已被 Slurm 接收且未确认终止；回执不确定时保持 HELD，交给 Reconciler 判定。

### 2.5 任务

```sql
CREATE TABLE jobs (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES tenants(id),
  project_id    uuid NOT NULL REFERENCES projects(id),
  batch_id      uuid REFERENCES batches(id),
  workflow_step_id uuid REFERENCES workflow_steps(id),
  template_version_id uuid NOT NULL REFERENCES template_versions(id),
  application_version_id uuid NOT NULL REFERENCES application_versions(id),
  status        text NOT NULL,
  priority      integer NOT NULL DEFAULT 100,   -- 数值越大越优先
  parameters    jsonb NOT NULL,
  resource_request jsonb NOT NULL,
  input_manifest jsonb NOT NULL,   -- [{artifact_id, role, sha256, filename}]
  env_snapshot  jsonb NOT NULL,     -- 软件版本/镜像/运行时变量快照
  idempotency_key text NOT NULL,
  request_hash  text NOT NULL,      -- 归一化请求体的 sha256，用于幂等冲突判定
  submitter_id  uuid NOT NULL REFERENCES users(id),
  name          text,
  error_code    text,
  error_message text,
  version       integer NOT NULL DEFAULT 1,     -- 乐观锁
  queued_at     timestamptz,
  started_at    timestamptz,
  finished_at   timestamptz,
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, idempotency_key)
);
CREATE INDEX ON jobs (status, priority DESC, created_at);
CREATE INDEX ON jobs (tenant_id, project_id, created_at DESC);
CREATE INDEX ON jobs (batch_id);

CREATE TABLE job_attempts (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  job_id        uuid NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  attempt_number integer NOT NULL,
  cluster_id    uuid REFERENCES clusters(id),
  pool_id       uuid REFERENCES resource_pools(id),
  external_job_id text,              -- Slurm JobID
  status        text NOT NULL,        -- PREPARING|SUBMITTED|RUNNING|COLLECTING|SUCCEEDED|FAILED|CANCELLED
  exit_code     integer,
  failure_category text,             -- INPUT_ERROR|RUNTIME_ERROR|OOM|NOT_CONVERGED|NODE_FAILURE|TIMEOUT|CANCELLED
  failure_detail jsonb,
  submitted_at  timestamptz,
  started_at    timestamptz,
  finished_at   timestamptz,
  workspace_path text,               -- /workspace/{t}/{p}/{job}/{attempt}
  submit_receipt jsonb,              -- Executor 侧持久化回执副本
  version       integer NOT NULL DEFAULT 1,
  created_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (job_id, attempt_number)
);
CREATE INDEX ON job_attempts (status);
CREATE INDEX ON job_attempts (external_job_id);

CREATE TABLE job_events (
  id            bigserial PRIMARY KEY,
  job_id        uuid NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  attempt_id    uuid REFERENCES job_attempts(id),
  seq           integer NOT NULL,     -- 同一 job 内递增
  from_status   text,
  to_status     text NOT NULL,
  actor_type    text NOT NULL,        -- USER|SYSTEM|EXECUTOR|SCHEDULER
  actor_id      uuid,
  message       text,
  payload       jsonb NOT NULL DEFAULT '{}',
  created_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (job_id, seq)
);
CREATE INDEX ON job_events (job_id, seq);
```

`job_events` 是**只追加**的事件流，前端"状态时间线"直接渲染它，不自行推导状态。

### 2.6 批次与工作流

```sql
CREATE TABLE batches (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES tenants(id),
  project_id    uuid NOT NULL REFERENCES projects(id),
  template_version_id uuid NOT NULL REFERENCES template_versions(id),
  name          text NOT NULL,
  status        text NOT NULL DEFAULT 'CREATING', -- CREATING|RUNNING|DONE|CANCELLED|FAILED
  param_set    jsonb NOT NULL,        -- [{index, parameters, resource_request}]
  total_count  integer NOT NULL,
  success_count integer NOT NULL DEFAULT 0,
  failed_count integer NOT NULL DEFAULT 0,
  max_concurrency integer NOT NULL,
  priority      integer NOT NULL DEFAULT 100,
  created_by    uuid NOT NULL REFERENCES users(id),
  created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE batch_jobs (
  batch_id      uuid NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
  parameter_index integer NOT NULL,
  job_id        uuid NOT NULL REFERENCES jobs(id),
  status        text NOT NULL,
  PRIMARY KEY (batch_id, parameter_index)   -- 防重复生成
);

CREATE TABLE workflow_runs (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES tenants(id),
  project_id    uuid NOT NULL REFERENCES projects(id),
  definition    jsonb NOT NULL,       -- 有序步骤 + 依赖
  definition_version integer NOT NULL DEFAULT 1,
  status        text NOT NULL,
  created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE workflow_steps (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  run_id        uuid NOT NULL REFERENCES workflow_runs(id) ON DELETE CASCADE,
  step_index    integer NOT NULL,
  template_version_id uuid NOT NULL REFERENCES template_versions(id),
  depends_on    integer[],            -- 前置 step_index 数组（MVP 为链式）
  job_id        uuid REFERENCES jobs(id),
  status        text NOT NULL,
  UNIQUE (run_id, step_index)
);
```

### 2.7 文件、结果与计量

```sql
CREATE TABLE artifacts (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES tenants(id),
  project_id    uuid NOT NULL REFERENCES projects(id),
  job_id        uuid REFERENCES jobs(id),
  attempt_id    uuid REFERENCES job_attempts(id),
  kind          text NOT NULL,        -- INPUT|OUTPUT|LOG|CHECKPOINT|RESULT_SUMMARY
  filename      text NOT NULL,
  object_key    text NOT NULL,        -- s3://bucket/tenant/project/...
  content_type  text,
  size_bytes    bigint NOT NULL,
  checksum_sha256 text NOT NULL,
  retention_class text NOT NULL DEFAULT 'STANDARD', -- PERMANENT|STANDARD|EPHEMERAL
  expires_at    timestamptz,
  created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON artifacts (job_id, kind);
CREATE INDEX ON artifacts (tenant_id, project_id, created_at DESC);

CREATE TABLE result_summaries (         -- 解析产物
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES tenants(id),
  project_id    uuid NOT NULL REFERENCES projects(id),
  job_id        uuid NOT NULL REFERENCES jobs(id),
  attempt_id    uuid NOT NULL REFERENCES job_attempts(id),
  parser_key    text NOT NULL,
  parser_version text NOT NULL,
  computation_status text NOT NULL,    -- CONVERGED|NOT_CONVERGED|INVALID|UNKNOWN
  metrics       jsonb NOT NULL,       -- {"energy_per_atom":{"value":-3.21,"unit":"eV"},...}
  validation    jsonb NOT NULL DEFAULT '{}',  -- 规则/阈值/通过与否
  artifact_id   uuid REFERENCES artifacts(id),
  created_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (attempt_id, parser_key, parser_version)
);

CREATE TABLE usage_records (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES tenants(id),
  project_id    uuid NOT NULL REFERENCES projects(id),
  job_id        uuid NOT NULL REFERENCES jobs(id),
  attempt_id    uuid NOT NULL REFERENCES job_attempts(id),
  pool_id       uuid REFERENCES resource_pools(id),
  source        text NOT NULL,        -- SLURM_SACCT | PLATFORM_ESTIMATE
  external_ref  text,                 -- sacct JobID+step，去重键
  cpu_cores     integer NOT NULL,
  gpu_count     integer NOT NULL DEFAULT 0,
  mem_mb        bigint NOT NULL,
  duration_seconds numeric NOT NULL,
  core_hours    numeric NOT NULL,     -- cpu_cores * hours
  gpu_hours     numeric NOT NULL,
  mem_gb_hours  numeric NOT NULL,
  status        text NOT NULL,        -- CHARGED | VOID
  recorded_at   timestamptz NOT NULL DEFAULT now(),
  UNIQUE (attempt_id, external_ref)
);
CREATE INDEX ON usage_records (tenant_id, recorded_at DESC);

CREATE TABLE audit_logs (
  id            bigserial PRIMARY KEY,
  tenant_id     uuid,
  actor_user_id uuid,
  actor_type    text NOT NULL,        -- USER|SYSTEM|EXECUTOR
  action        text NOT NULL,        -- JOB_CANCEL / DATA_DOWNLOAD / ADMIN_DATA_ACCESS ...
  resource_type text NOT NULL,
  resource_id   text,
  result        text NOT NULL,        -- ALLOW | DENY
  detail        jsonb NOT NULL DEFAULT '{}',
  ip            inet,
  created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON audit_logs (tenant_id, created_at DESC);
```

### 2.8 消息、Executor 命令与幂等

```sql
-- Transactional Outbox：与业务写同事务提交
CREATE TABLE outbox_events (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  topic         text NOT NULL,
  aggregate_type text NOT NULL,
  aggregate_id  uuid NOT NULL,
  payload       jsonb NOT NULL,
  status        text NOT NULL DEFAULT 'PENDING', -- PENDING|PUBLISHED
  attempts      integer NOT NULL DEFAULT 0,
  available_at  timestamptz NOT NULL DEFAULT now(),
  published_at  timestamptz,
  created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON outbox_events (status, available_at);

-- 平台 → Executor 的持久化命令（Executor 出站拉取）
CREATE TABLE executor_commands (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  cluster_id    uuid NOT NULL REFERENCES clusters(id),
  command_type  text NOT NULL,        -- PREPARE|SUBMIT|CANCEL|COLLECT|SYNC
  attempt_id    uuid REFERENCES job_attempts(id),
  payload       jsonb NOT NULL,
  status        text NOT NULL DEFAULT 'PENDING', -- PENDING|ACKED|DONE|FAILED
  result        jsonb,
  available_at  timestamptz NOT NULL DEFAULT now(),
  lease_until   timestamptz,
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON executor_commands (cluster_id, status, available_at);

-- Executor 提交回执（回执丢失时按 attempt_id 反查 Slurm 元数据）
CREATE TABLE submit_receipts (
  attempt_id    uuid PRIMARY KEY REFERENCES job_attempts(id),
  external_job_id text,
  submitted_at  timestamptz,
  sbatch_stdout text,
  idempotency_token text NOT NULL,
  created_at    timestamptz NOT NULL DEFAULT now()
);
```

**幂等键规则**：`idempotency_key` 在租户内唯一。重复请求：
- `request_hash` 相同 → 返回原 Job（HTTP 200 + 原 id）；
- `request_hash` 不同 → HTTP 409 `IDEMPOTENCY_KEY_CONFLICT`。

`request_hash` = 对 `{"template_version_id","parameters","resource_request","input_manifest"}` 做 key 排序 + 规范化 JSON 后 sha256。

---

## 3. 任务状态机

### 3.1 Job 状态

```
                 ┌──────────────┐
                 │   CREATED    │
                 └──────┬───────┘
                        │ 校验通过
                 ┌──────▼───────┐   校验失败
                 │  VALIDATING  ├──────────────► REJECTED (终态)
                 └──────┬───────┘
                        │
                 ┌──────▼───────┐   配额/资源不可满足
                 │   QUEUED     ├──────────────► REJECTED
                 └──────┬───────┘
                        │ 派发成功
                 ┌──────▼───────┐   派发失败且可重试
                 │ DISPATCHING  ├──────────────► RETRY_WAIT ──┐
                 └──────┬───────┘                              │
                        │ 提交确认                       ┌──────▼────┐
                 ┌──────▼───────┐                       │  QUEUED   │
                 │  SUBMITTED   │◄──────────────────────┤（重新排队）│
                 └──────┬───────┘                       └───────────┘
                        │ 作业开始
                 ┌──────▼───────┐   取消请求
                 │   RUNNING    ├──────────────► CANCELLING ──► CANCELLED (终态)
                 └──────┬───────┘
                        │ 作业结束
                 ┌──────▼───────┐
                 │  COLLECTING  │  日志与结果回传 + 解析 + 归档
                 └──────┬───────┘
                        │
          ┌─────────────┼─────────────┐
          ▼             ▼             ▼
    ┌──────────┐  ┌──────────┐  ┌──────────┐
    │ SUCCEEDED│  │  FAILED  │  │ CANCELLED│   （终态）
    └──────────┘  └──────────┘  └──────────┘
```

规则：

- 状态迁移由 `domain/job/state_machine.py` 的一张静态表定义，非法迁移抛 `InvalidTransition`，禁止在业务代码里直接写 `job.status = ...`。
- 每次迁移在**同一事务**内写 `jobs.status` 与 `job_events` 一行（`seq = max(seq)+1`），保证时间线与状态永不脱节。
- `jobs.version` 乐观锁：更新语句带 `WHERE id=:id AND version=:ver`，影响行数为 0 → 抛 `ConcurrentModification`，由上层重试（≤3 次）。
- **Job 状态 ≠ Attempt 状态**：Attempt 失败时 Job 可能进入 `RETRY_WAIT`，由重试策略决定是否重新排队；达到重试上限才 `FAILED`。
- **业务成功 ≠ 退出码 0**：`COLLECTING` 阶段必须通过解析器的科学有效性判定，才允许进入 `SUCCEEDED`。判定失败 → `FAILED(failure_category=NOT_CONVERGED)`，且**不自动重算**。

### 3.2 Attempt 状态

`PREPARING → SUBMITTED → RUNNING → COLLECTING → SUCCEEDED | FAILED | CANCELLED`

Attempt 与 Job 分离的目的：重试产生新 Attempt 行，旧 Attempt 保留集群映射、退出码、失败原因与计量记录，便于事后追责与成本归因。

### 3.3 重试策略（配置于 `application_versions.runtime_env.retry_policy`）

| 失败类别 | 自动重试 | 次数 | 退避 |
| --- | --- | --- | --- |
| NODE_FAILURE | 是 | 2 | 指数退避 60s / 300s |
| TIMEOUT | 否（仅允许用户显式重试并调整资源） | 0 | — |
| OOM | 否（除非模板允许自动扩容且未超上限） | 0 | — |
| INPUT_ERROR / PARAM_ERROR | 否 | 0 | — |
| NOT_CONVERGED | 否（必须人工/算法侧调整参数） | 0 | — |
| NETWORK / ARCHIVE | 是 | 5 | 指数退避 10s~5min（只重试归档/解析，不重算） |

---

## 4. API 契约

### 4.1 通用约定

- 基址 `/api/v1`；请求与响应均为 `application/json`，文件上传用 `multipart/form-data` 或预签名直传。
- 鉴权：`Authorization: Bearer <JWT>`。JWT claims 含 `sub`(user_id)、`tenants[]`(role 映射)、`is_platform_admin`、`exp`。
- 租户上下文：请求头 `X-Tenant-Id`（或 JWT 中单租户默认），服务端强制校验用户在该租户的 membership。
- Executor 鉴权：`Authorization: Bearer <cluster_executor_token>`，只可访问 `/api/v1/executor/*`。
- 分页：游标式 `?cursor=&limit=`（默认 50，最大 200），响应含 `next_cursor`。列表响应统一包一层：`{"items":[...], "next_cursor": "..."}`。
- 错误体统一：
  ```json
  {"error": {"code": "QUOTA_EXCEEDED", "message": "并发任务数已达上限 (10)", "details": {...}, "request_id": "01J..."}}
  ```
  错误码表：`VALIDATION_ERROR` `TENANT_FORBIDDEN` `PROJECT_FORBIDDEN` `NOT_FOUND` `IDEMPOTENCY_KEY_CONFLICT` `QUOTA_EXCEEDED` `RESOURCE_UNAVAILABLE` `TEMPLATE_INVALID` `SOFTWARE_NOT_LICENSED` `INVALID_TRANSITION` `CONCURRENT_MODIFICATION` `RATE_LIMITED` `INTERNAL_ERROR`。
- 所有响应带 `X-Request-Id`，与 `job_id`/`attempt_id` 一起进入日志与链路追踪。
- 写接口支持 `Idempotency-Key` 头（与 `jobs.idempotency_key` 同值语义）。

### 4.2 主要端点

**项目**

```
POST   /api/v1/projects                      创建项目
GET    /api/v1/projects?cursor=&limit=       项目列表（租户内）
GET    /api/v1/projects/{project_id}         项目详情
GET    /api/v1/projects/{project_id}/members 成员列表
POST   /api/v1/projects/{project_id}/members 添加成员
DELETE /api/v1/projects/{project_id}/members/{user_id}
```

**软件与模板**

```
GET    /api/v1/applications?category=&q=     软件列表（租户可见 + 授权过滤）
GET    /api/v1/applications/{id}/versions    版本列表
GET    /api/v1/templates?application_id=     模板列表
GET    /api/v1/templates/{template_version_id} 模板详情（含 input_schema）
POST   /api/v1/templates/{template_version_id}/validate  预校验参数（不落库）
```

**任务**

```
POST   /api/v1/jobs                         提交任务 → 202 + {id, status}
GET    /api/v1/jobs?project_id=&status=&batch_id=&from=&to=&cursor=
GET    /api/v1/jobs/{job_id}                详情（含 attempts、artifacts 摘要、usage）
GET    /api/v1/jobs/{job_id}/events         事件时间线
GET    /api/v1/jobs/{job_id}/logs?attempt_id=&tail=  日志（返回预签名 URL 或文本片段）
GET    /api/v1/jobs/{job_id}/artifacts      结果文件列表
GET    /api/v1/jobs/{job_id}/usage          本任务的计量明细
POST   /api/v1/jobs/{job_id}/cancel         取消
POST   /api/v1/jobs/{job_id}/retry          重试（可指定新资源规格）
GET    /api/v1/jobs/{job_id}/result         结构化解析结果
```

提交任务请求体：

```json
{
  "project_id": "uuid",
  "template_version_id": "uuid",
  "parameters": {"kpoint": "8 8 8", "encut": 520, "max_scf_iter": 100},
  "resource_request": {"cpu_cores": 32, "mem_mb": 65536, "gpu_count": 0, "max_runtime_seconds": 86400},
  "inputs": [{"role": "structure", "artifact_id": "uuid", "filename": "POSCAR"}],
  "name": "Fe-8x8x8-scf",
  "idempotency_key": "user-supplied-or-server-derived",
  "priority": 100
}
```

响应 `202 Accepted`：

```json
{
  "id": "…uuid",
  "status": "CREATED",
  "created_at": "2026-12-25T09:00:00Z",
  "idempotent_replay": false,
  "_links": {"self": "/api/v1/jobs/…", "events": "/api/v1/jobs/…/events"}
}
```

**批次**

```
POST   /api/v1/batches                      创建批次（异步分片生成 job）
GET    /api/v1/batches?project_id=          批次列表
GET    /api/v1/batches/{batch_id}           批次详情（含分片状态分布）
GET    /api/v1/batches/{batch_id}/jobs      批次内任务（分页）
POST   /api/v1/batches/{batch_id}/cancel   批量取消
POST   /api/v1/batches/{batch_id}/retry_failed  失败重试
GET    /api/v1/batches/{batch_id}/export   失败原因导出 CSV
```

**配额与用量**

```
GET    /api/v1/quotas                       当前租户配额（生效值 + 已用 + 剩余）
GET    /api/v1/usage?from=&to=&group_by=   用量统计（core_hours/gpu_hours/mem_gb_hours）
GET    /api/v1/usage/summary                汇总看板数据
```

**管理后台（平台级）**

```
POST   /api/v1/admin/tenants                / GET / PATCH
POST   /api/v1/admin/users/{id}/grant-data  平台管理员的数据授权
GET    /api/v1/admin/clusters               集群列表 + 心跳
POST   /api/v1/admin/clusters/{id}/pools    资源池管理
PUT    /api/v1/admin/quotas/{tenant_id}     设置配额
POST   /api/v1/admin/templates              发布模板版本
GET    /api/v1/admin/audit-logs             审计日志查询
```

**Executor 接口（仅服务凭据）**

```
POST   /api/v1/executor/heartbeat              心跳 + 资源快照
GET    /api/v1/executor/commands?limit=        拉取待执行命令（长轮询）
POST   /api/v1/executor/commands/{id}/ack      命令回执
POST   /api/v1/executor/attempts/{id}/submit   提交 Slurm 后回写 external_job_id
POST   /api/v1/executor/attempts/{id}/status   状态上报
POST   /api/v1/executor/attempts/{id}/logs     日志/结果回传（先传对象存储直传，再回调元数据）
POST   /api/v1/executor/artifacts/upload-url   申请预签名上传 URL
```

---

## 5. 调度器（apps/scheduler）

### 5.1 主循环

```
每 2 秒（可配）：
  1. 事务 A：SELECT ... FROM jobs WHERE status='QUEUED' 
        ORDER BY priority DESC, queued_at ASC
        FOR UPDATE SKIP LOCKED LIMIT 32
     → 拿到候选（多实例并发不冲突）
  2. 对每个候选：
       a. 硬性过滤 → 无可用集群则回写 REJECTED/或退回 QUEUED 并退避
       b. 候选集群评分 → 选最高分
       c. 事务 B（原子）：再次锁 job → 检查配额 → 写 resource_reservations(HELD)
          → 建 job_attempts(PREPARING) → job.status=DISPATCHING
          → 写 dispatch_records + executor_commands(SUBMIT)
          → 写 outbox_event → 提交
  3. 事务 C：Outbox 发布器扫描 PENDING → 发到 RabbitMQ → 标 PUBLISHED
```

**关键约束**：配额检查与预占必须在**同一事务**内（`SELECT ... FOR UPDATE` 锁住 `tenant_quotas` 行 + `resource_reservations` 聚合），否则多实例会超卖。实现方式：

```sql
-- 事务 B 内
SELECT coalesce(sum(cpu_cores),0) FROM resource_reservations
 WHERE tenant_id=:t AND status IN ('HELD','ACTIVE');
-- 与 quota.max_cpu_cores 比较，超限则整笔回滚并把 job 退回 QUEUED（记录 next_eligible_at）
```

### 5.2 硬性过滤（任一不满足即淘汰）

1. 集群健康：`clusters.status = 'HEALTHY'` 且 `last_heartbeat_at` 在 90s 内。
2. 租户授权：资源池 `tenant_allowlist` 含该租户或为空。
3. 软件可用：该 `application_version` 在该集群的 `module_name` / `container_image` 已就绪（由 Executor 上报的 `software_availability` 判断）。
4. 资源规格：请求落在 `resource_bounds` 与资源池容量之内。
5. 许可：`license_type = COMMERCIAL` 的软件需要租户有有效授权（`tenant_software_grants`）。
6. 数据驻留：模板声明 `data_residency` 约束时，只选满足的集群。

### 5.3 集群评分

```
score = w_pool * pool_weight_norm
      + w_fit * resource_fit        -- 请求/池容量 的匹配度（过小浪费、过大不可调度）
      + w_queue * (1 - queue_pressure)  -- 由 Executor 上报的队列长度归一化
      + w_data * data_locality        -- 输入文件所在区域与集群一致则满分
      - w_penalty * penalty(节点数/特殊约束)
```

权重为配置项，默认 `w_fit=0.35, w_queue=0.30, w_data=0.20, w_pool=0.15`。评分只在候选集合内使用，不做全局最优。

### 5.4 公平性

- 每个租户维护 `dispatch_tokens`（令牌桶，按租户权重分配），调度器按 `tokens / 需求` 排序取任务，防止单租户独占队列。
- 老化：`effective_priority = priority + floor(waiting_seconds / aging_interval)`（默认 interval=300s），避免大任务饥饿。
- 允许有限跳过（`max_skip = 3`）：连续 3 次因配额/资源被拒后，向下顺延取下一个候选；仍不可行则 job 进入 `RETRY_WAIT` 并延后重试。
- 空闲资源可借用，但**不得突破硬配额**（软上限可临时上浮 ≤10%，在 `tenant_quotas.borrow_percent` 配置）。

### 5.5 幂等与恢复

- 派发前检查 `dispatch_records`（唯一键 `attempt_id`）：已存在则不重复派发。
- Executor 侧 `submit_receipts` 落 SQLite 原子写（`attempt_id` 唯一）。若 `sbatch` 返回回执丢失，Executor 用 `idempotency_token`（= attempt_id）在 Slurm 侧反查 `sacct -j`；查到 → 补写回执；查不到且超阈值 → 报 `SUBMIT_UNKNOWN`，Job 进入协调态，由 Reconciler 判定。

---

## 6. Cluster Executor（集群执行代理）

### 6.1 形态与职责

每个集群登录节点部署一个 Executor（systemd 或 K8s Deployment + hostPath 挂载 Slurm 命令）。职责：

- **资源发现**：周期采集 `sinfo` / `scontrol show nodes` / `squeue` 聚合队列 → 上报快照。
- **输入准备**：按 `executor_commands(PREPARE)` 拉取输入文件到工作目录，校验 sha256。
- **提交**：按模板生成 sbatch 脚本 → `sbatch --parsable` → 回写 `external_job_id`。
- **状态同步**：`squeue` + `sacct` 查询 → 上报。
- **取消**：`scancel`。
- **采集**：日志 tail、结果文件打包 → 对象存储直传 → 回调元数据。
- **心跳**：每 30s；连续 3 次缺失 → 集群标记 `SUSPECT`。

### 6.2 工作目录规范

```
/workspace/{tenant_id}/{project_id}/{job_id}/{attempt_id}/
├── input/      # 校验后的输入文件
├── output/     # 求解器产物
├── logs/       # slurm-%j.out, stderr, app.log
├── checkpoint/ # 检查点
└── metadata.json  # attempt、模板、参数、资源、sbatch 脚本副本
```

目录权限：运行身份 = 该租户的受限服务账号（`slurm` uid + tenant gid），跨租户不可读；`metadata.json` 记录软件版本、镜像摘要、sbatch 脚本内容，供追溯。

### 6.3 sbatch 脚本生成

由模板 `resource_policy` 渲染，禁止用户直接提交脚本：

```bash
#!/bin/bash
#SBATCH --job-name={job_name}
#SBATCH --partition={partition}
#SBATCH --cpus-per-task={cpu_cores}
#SBATCH --mem={mem_mb}M
#SBATCH --gres=gpu:{gpu_count}:{gpu_type}
#SBATCH --nodes={nodes}
#SBATCH --time={hh:mm:ss}
#SBATCH --output={logs}/slurm-%j.out
#SBATCH --error={logs}/slurm-%j.err
set -euo pipefail
module load {module_name}
{entry_command} {param_flags}
```

`entry_command` 与 `param_flags` 来自审批后的模板定义 + 参数 schema 渲染，参数一律用 `--flag=value` 形式并做 shell 转义（禁止拼接裸字符串，防命令注入）。

### 6.4 Executor ↔ 平台协议

- Executor 出站长轮询 `GET /api/v1/executor/commands`（长轮询 30s），平台返回待执行命令 + 租约。
- Executor 执行后 `POST /api/v1/executor/commands/{id}/ack` 回传结果；失败命令 `FAILED` + 错误信息，由平台决定重试。
- 命令幂等：Executor 记录已处理的 `command_id`，重复下发不重复执行（除 CANCEL 幂等天然安全）。
- 大文件不走 HTTP：Executor 向平台申请预签名 URL，直传对象存储，完成后回调元数据 + sha256。

---

## 7. Reconciler（状态协调器）

周期 15s 执行三组对账：

**A. 平台 ↔ Executor**
- 平台记录了 `DISPATCHING` 但 `job_attempts.external_job_id` 为空且超过阈值（如 120s）→ 询问 Executor；Executor 无记录 → 判定未提交 → 释放预占 + 重建 Attempt 或退回 QUEUED。
- 平台为 `SUBMITTED/RUNNING`，但 Executor 心跳正常却报"无此作业" → 判定作业已消失（被外部删除/节点故障）→ 置 FAILED(failure_category=NODE_FAILURE) → 按策略重试。

**B. 平台 ↔ Slurm（通过 Executor）**
- 拉取 `sacct` 中该集群 recent jobs，与 `job_attempts` 比对：Slurm 已 COMPLETED 但平台仍 RUNNING → 推进到 COLLECTING 触发采集。
- Slurm FAILED/CANCELLED/TIMEOUT → 写 `failure_category` 并触发重试策略。

**C. 内部一致性**
- `resource_reservations` 仍为 HELD/ACTIVE，但对应 Attempt 已终态 → 释放。
- `jobs.status` 与最近 `job_events.to_status` 不一致 → 以事件流为准修正并告警。
- 长时间停留在 `COLLECTING`（如 30min）→ 重新下发 COLLECT 命令（最多 3 次）。
- `outbox_events` PENDING 超过 5min → 告警。

**关键原则**：集群失联 ≠ 任务失败。集群 `SUSPECT` 时暂停新派发，但保留 `RUNNING` 任务状态直到集群恢复或人工介入。

---

## 8. 结果解析与科学有效性

解析器注册表：`application_versions.parser_key` → `application_adapters/parsers/{key}/v{n}.py`。

流程（Worker）：

```
1. 检查退出码与输出完整性（output_spec 中必需产物是否存在、size>0）
2. 调用版本化解析器 → 抽取指标 + 单位 + 计算状态
3. 规则判定（由算法团队定义的 rules JSON）：
     {"required": ["energy_per_atom"],
      "rules": [{"metric":"energy_per_atom","op":"<","value":-3.0,"unit":"eV"}],
      "convergence": {"field":"scf_iterations","max":100,"converged_field":"converged"}}
4. 判定：CONVERGED / NOT_CONVERGED / INVALID / UNKNOWN
5. 写 result_summaries + 归档产物
```

区分五层成功：

| 层次 | 判定 |
| --- | --- |
| 进程成功 | exit_code == 0 |
| 计算正常结束 | Slurm COMPLETED |
| 数值收敛 | 解析器读到收敛标志 |
| 科学有效 | 规则集通过 |
| 解析成功 | 指标抽取无异常 |

任一层失败 → Job 不得进入 `SUCCEEDED`。**解析失败只重试解析**（幂等重写 `result_summaries`），不重算。

---

## 9. 资源计量

- 主数据源：Slurm `sacct`（`JobID` + `State` + `AllocTRES%` + `Elapsed` + `MaxRSS`）。若集群未启用 SlurmDBD，Executor 用 `sacct -b -X` 导出并回传。
- 去重：`usage_records UNIQUE(attempt_id, external_ref)`；`external_ref = f"{slurm_job_id}:{step}"`。
- 公式：
  - `core_hours = AllocCPUS × ElapsedHours`
  - `gpu_hours = AllocTRES 中 gpu 数 × ElapsedHours`
  - `mem_gb_hours = MaxRSS(GB) × ElapsedHours`
- 失败、取消、重试尝试**全额计入**（已占用资源），除非模板标记 `no_charge_on_failure`（默认不标记）。
- 周期配额按 `usage_records.status='CHARGED'` 聚合，与 `tenant_quotas.period_start/end` 对齐。
- 平台估算值（`source=PLATFORM_ESTIMATE`）仅在 sacct 不可得时兜底，并在管理后台标记数据质量。
- 计量一致性校验：每 15 分钟抽样比对平台值与 sacct，差异 >2% 告警。

---

## 10. 消息与最终一致性

- Transactional Outbox：业务写与 `outbox_events` 同事务提交；独立发布器（Scheduler 进程内的一个线程，或单独 `outbox` 进程）扫描 PENDING 发 RabbitMQ，成功标 PUBLISHED，失败按指数退避重试（`attempts` 计数 + `available_at`）。
- 消费语义：**至少一次**。幂等靠：
  - 事件 ID 去重表 `processed_events(event_id PK, processed_at)`；
  - 状态机只接受合法迁移（重复投递不改变结果）；
  - `job_attempts` 唯一约束 `(job_id, attempt_number)`；
  - 乐观锁 `version`。
- 消息仅用于**唤醒**（"有新任务待调度"、"有作业状态变化"），任何消费者都必须能通过读库重新得到真实状态；禁止把消息内容当作事实来源。
- 跨 PostgreSQL 与 Slurm **不承诺分布式 Exactly Once**，一致性由 Reconciler 兜底。

---

## 11. 鉴权、隔离与安全

- 认证：OIDC / LDAP 登录后签发 JWT（15 min）+ Refresh Token；Executor 用独立静态 token（哈希存储、可轮换、绑定集群 IP 白名单）。
- 授权：每个查询入口必须经过 `TenantContext` + `require_project_role(...)` 依赖；平台管理员访问科研数据需 `admin_data_grants` 且每次访问写 `audit_logs`（result=DENY 也记录）。
- 文件访问：Artifact 下载走预签名 URL，签名有效期 ≤ 15 min，且 URL 由服务端按权限检查后才签发；跨租户引用在服务层硬拒。
- 禁止：任意路径访问（工作目录由平台生成并校验前缀）、普通用户提交任意脚本（只允许模板渲染）、未授权软件执行。
- 传输：内网 TLS；对象存储服务端加密 + 私有桶。
- 审计：任务提交/取消/重试、文件下载、配额变更、模板发布、平台管理员数据访问，全部落 `audit_logs`。

---

## 12. 可观测性

**指标（Prometheus）**

| 指标 | 类型 | 用途 |
| --- | --- | --- |
| `api_request_duration_seconds{method,path,status}` | Histogram | API 延迟 |
| `scheduler_queue_depth{status}` | Gauge | 队列积压 |
| `scheduler_dispatch_total{result,cluster}` | Counter | 派发成功率 |
| `scheduler_wait_seconds` | Histogram | 排队时间分布 |
| `cluster_heartbeat_age_seconds{cluster}` | Gauge | 集群健康 |
| `job_status_total{status}` | Counter | 任务状态流转 |
| `artifact_archive_total{result}` | Counter | 归档成功率 |
| `usage_metering_deviation_ratio` | Gauge | 计量一致性 |
| `executor_command_latency_seconds{type}` | Histogram | Executor 指令时延 |

**追踪**：OpenTelemetry，贯穿 `request_id → job_id → attempt_id → dispatch_id → slurm_job_id → artifact_id`。跨 Executor 边界通过 W3C traceparent 透传。

**日志**：结构化 JSON，含 `request_id/job_id/attempt_id/tenant_id`。禁止打印参数明文中的敏感字段与密码。

**告警**：集群离线、调度积压 > N 分钟、派发失败率突增、对象存储不足、失败率突增、归档失败率、计量偏差超阈值。

---

## 13. 部署与高可用

| 组件 | 副本 | 说明 |
| --- | --- | --- |
| api | 2+ | 无状态，Nginx/Ingress 负载均衡 |
| scheduler | 2+ | 通过 SKIP LOCKED 并行工作；建议 ≤4，过多会加剧行锁争用 |
| worker | 2+ | 按队列分区消费 |
| reconciler | 1（主备 + 分布式锁） | 使用 PG advisory lock 保证单活 |
| executor | 每集群 1（+ 守护重启） | systemd `Restart=always` |
| PostgreSQL | 主备 + WAL 归档 | 定期全备 + PITR |
| RabbitMQ | 镜像队列 | 允许重投 |
| MinIO/S3 | 多副本 | 版本管理 + 跨机架冗余 |

关键点：
- Scheduler / Worker / Reconciler 无状态，崩溃重启不丢任务（事实在库里）。
- Executor 提交记录本地持久化（SQLite），进程崩溃后可恢复"已提交未回执"的作业。
- 数据库恢复演练：季度级 PITR 演练 + 一致性校验脚本。
- 对象存储：跨租户桶前缀隔离 + 生命周期规则按 `retention_class` 清理。

---

## 14. 测试策略

**单元（无 mock，纯 domain）**
- 状态机：全部合法/非法迁移用例。
- 配额聚合、评分函数、模板 schema 校验、参数渲染转义。
- Slurm 输出解析（sacct/squeue/sinfo 样本固化为 fixture）。
- 解析器：各软件解析与规则判定。

**集成（testcontainers 起 PG + Rabbit + MinIO）**
- 事务边界：预占与配额同事务（并发 20 线程提交，断言不超卖）。
- Outbox → 消息 → 消费幂等（重复投递 3 次，结果一致）。
- 乐观锁并发更新冲突。
- 幂等键：同键同请求返回原 job；同键异请求返回 409。
- 游标分页稳定性。

**契约（cluster-executor 与平台）**
- Executor 协议：命令下发/ack/失败重试、预签名上传、状态上报。
- 用 OpenAPI 生成 mock server 做双向契约测试。

**端到端（docker-compose + 假 Slurm）**
- 完整闭环：提交 → 派发 → Executor 模拟执行 → 回传 → 解析 → 归档 → 计量 → 释放预占。
- 故障注入：API 重启、Scheduler 重启、Executor 重启、回执丢失、消息重复、集群断网、节点故障、归档失败、取消与完成竞争。
- 隔离测试：跨租户访问 job/文件、越权取消、未授权软件、配额绕过。

**性能**
- 10 万 job 数据量下的查询 P95、1000 并发的提交 P95、队列积压恢复速度。

---

## 15. 后端交付顺序（与前端并行但先后端可跑通）

| 里程碑 | 内容 | 完成标志 |
| --- | --- | --- |
| B1 | 工程骨架、配置、日志、DB 迁移、鉴权、租户/项目/RBAC | curl 可创建租户与项目 |
| B2 | 领域模型、状态机、Job 持久化、幂等提交 API | 提交返回 202 + Job ID |
| B3 | 模板/软件注册表、参数校验、资源校验 | 非法参数被 400 拒绝 |
| B4 | Cluster Executor + Slurm 适配（假集群可跑）+ 派发 | 状态能从 CREATED 走到 SUCCEEDED |
| B5 | Reconciler、取消、重试、故障注入通过 | 断网/重启不丢任务 |
| B6 | 配额、预占、评分、公平性、批次 | 多租户并发不超卖 |
| B7 | Artifact 归档、解析器、结果结构化、计量 | 计量与 sacct 差异 ≤2% |
| B8 | 管理后台 API、审计、可观测性、压测 | 指标看板与告警就绪 |

---

## 16. 后端风险与对策

| 风险 | 影响 | 对策 |
| --- | --- | --- |
| Slurm 会计数据延迟（sacct 异步落库） | 计量滞后、末次任务漏计 | 计量延迟 5 min 落账；Reconciler 定期回补最近 24h |
| 集群网络策略不允许入站 | Executor 无法被调用 | Executor 出站长轮询 + 数据库命令队列（已设计） |
| 无 SlurmDBD | 无历史计量 | Executor 定期导出 sacct 回传；否则用 PLATFORM_ESTIMATE 并标记质量 |
| 模板参数注入 | 命令注入 | 仅模板定义 flag，值走 `--flag=value` + 严格转义；审计模板发布 |
| 商业软件许可 | 违规使用 | 授权表 + 派发前硬过滤 + 审计 |
| 多调度器超卖 | 配额击穿 | 配额行 `FOR UPDATE` + 预占同事务（已设计） |
| 大量 Job 查询慢 | P95 超标 | 复合索引 + 按项目分区（后续按 created_at 分区） |
| 解析器随软件版本漂移 | 结果不可复现 | 解析器版本化，result_summaries 记录 parser_version |
