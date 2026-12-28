# 前端实施任务清单（可执行）

配套：[前端设计](02-frontend.md) · [后端设计](01-backend.md) · [后端任务清单](04-backend-tasklist.md) · [交付计划](03-delivery-plan.md)

本文把 [02-frontend.md](02-frontend.md) 拆成可分配、可并行、可验收的前端任务。
**第一版先做契约核对**——设计文档写于后端实现之前，部分接口在实现中改了形状，
照着设计文档写前端会撞墙，所以先把差异定死。

---

## 1. 契约核对：设计文档 vs 后端实际

后端已实现并验证（683 用例 / 46 张表 / **105 条对外路径**，契约见 `backend/openapi.json`）。
逐条比对前端设计文档引用的接口：

| 设计文档设想 | 后端实际 | 处置 |
| --- | --- | --- |
| `GET /jobs/{id}/logs?attempt_id=&tail=` | **无此路径** | 日志是 `kind=LOG` 的产物 → 用 `GET /artifacts?job_id=&kind=LOG` 列清单，再走 `POST /artifacts/batch-download-urls` 取预签名 URL 拉内容。前端自建 LogViewer 组件 |
| 解析结果摘要（结果卡） | `result_summaries` 表有数据，**但无对外路由** | **后端补一个只读接口** `GET /api/v1/jobs/{id}/results`（见 §1.1），否则结果页只能显示文件名 |
| `GET /api/v1/costs/estimate` | `GET /api/v1/usage/cost` | 按实际路径实现 |
| `/sso/callback` OIDC 回调 | 后端只有账号密码登录 | **不做 SSO**，登录页只保留账号密码 |
| 运行时拉 `/api/v1/openapi.json` | 后端把契约导出为文件 `backend/openapi.json`（CI 校验入库） | 类型生成读**文件**，不读运行时接口；契约变了 CI 直接失败 |
| 任务列表筛选：软件 / 批次 / 集群 / 名称 | `GET /jobs` 只支持 `project_id` / `status` | 前端只做**项目 + 状态**筛选；软件/名称筛选留待后端补参数 |
| 任务列表「核时」列 | `JobResponse` 不含用量 | 该列去掉；核时在用量页与任务详情里看 |
| 任务详情 Tab「本任务用量」 | `GET /usage/records` 只支持 `project_id` | 详情页不设独立用量 Tab，用量在 `/usage` 按项目看 |
| `/admin/jobs` 全局任务监控 | 无此路径 | **不做**该页（跨租户任务监控需要后端补） |
| 资源池页 `/resource-pools` | 有 `GET /api/v1/resource-pools` | 并入集群管理页展示 |
| 课题组页 | 有 `/api/v1/groups*` | 保留设计文档的 `/groups` |

### 1.1 需要后端补的一个接口

| ID | 接口 | 说明 | DoD |
| --- | --- | --- | --- |
| BE-RES-01 | `GET /api/v1/jobs/{job_id}/results` | 返回该任务各 Attempt 的解析结果摘要（指标、值、单位、有效性判定、解析器版本） | 无权访问返回 404；无结果返回空列表而非 404 |

**前端不因缺接口而降级**：结果卡是任务详情的核心信息，用"暂无结果"占位会让用户
误以为任务还没算完。该接口与前端 F6 同批交付。

---

## 2. 任务清单规范

| 字段 | 含义 | 约束 |
| --- | --- | --- |
| **ID** | 任务唯一标识 | `域-序号`，域见 §2.1 |
| **任务** | 一句话动词开头描述 | 动词具体（实现 / 接入 / 渲染 / 封装），禁止"优化""完善" |
| **产物** | 新建或修改的目录 / 文件 | 精确到路径，供并行分工避冲突 |
| **依赖** | 前置任务 ID | 无依赖写 `—`；不跨域循环 |
| **估算** | 人日 | 0.5–2.0；超过 2 人日必须继续拆分 |
| **DoD** | 完成判据 | 可执行的客观事实（命令、页面、断言），禁止"代码完成""界面正常" |

### 2.1 领域前缀与文件归属

同一前缀的任务由同一人负责，不同前缀之间文件不重叠，可安全并行。

| 前缀 | 领域 | 主要文件归属 |
| --- | --- | --- |
| `SKF` | 工程骨架与基础设施 | `frontend/` 根配置、`vite.config.ts`、`src/app/`、`src/styles/` |
| `API` | 接口层与类型生成 | `src/api/`（client、schema.d.ts、各域接口、hooks） |
| `AUTH` | 认证与租户上下文 | `src/features/auth/`、`src/hooks/useAuth*` |
| `PRJ` | 项目与课题组 | `src/features/projects/`、`src/features/groups/` |
| `CAT` | 软件与模板目录 | `src/features/catalog/` |
| `JOB` | 任务创建与任务中心 | `src/features/job-create/`、`src/features/job-center/` |
| `BAT` | 批量计算 | `src/features/batch/` |
| `USG` | 用量与成本 | `src/features/usage/` |
| `ADM` | 管理后台 | `src/features/admin/` |
| `COM` | 通用组件 | `src/components/`、`src/constants/`、`src/types/` |

### 2.2 通用 DoD（每条任务都隐含）

1. `pnpm typecheck`（`tsc --noEmit`，strict）通过；`pnpm lint`（ESLint）无 error。
2. `pnpm build` 通过，产物可由 Nginx 托管；单页路由有 fallback 配置。
3. 新增组件有 Storybook 式示例页或 Vitest 用例之一——不要求两者都有。
4. 接口类型来自 `src/api/schema.d.ts`（生成物，**禁止手改**）；手写类型只允许描述后端未覆盖的联合类型。
5. 租户上下文由 `useTenant` 统一注入 `X-Tenant-Id`，**页面不得自己拼请求头**。
6. 所有列表页统一走 `src/api/hooks/` 的 Query hooks，统一 `staleTime` 与轮询策略（见 §2.3）。
7. 破坏性变更（路由、契约字段）同步 [02-frontend.md](02-frontend.md) 与后端契约。

### 2.3 轮询与缓存约定（所有域共用）

| 场景 | 策略 |
| --- | --- |
| 任务列表 | `staleTime: 5s`；页面可见时 `refetchInterval: 5s`，隐藏时暂停 |
| 任务详情 | `staleTime: 3s`；状态非终态时 `refetchInterval: 4s` |
| 事件时间线 | 任务非终态时 `refetchInterval: 6s` |
| 配额 | `staleTime: 15s`；提交失败后 invalidate |
| 用量统计 | `staleTime: 60s` |
| 目录 / 项目 / 批次 | `staleTime: 30s`，不轮询 |

---

## 3. 任务清单

### 3.1 SKF · 工程骨架（9 人日）

| ID | 任务 | 产物 | 依赖 | 估算 | DoD |
| --- | --- | --- | --- | --- | --- |
| SKF-01 | 初始化前端工程与依赖 | `frontend/package.json`、`vite.config.ts`、`tsconfig*.json`、`.eslintrc`、`index.html` | — | 1.5 | `pnpm install && pnpm dev` 起得来；`pnpm build` 出静态产物 |
| SKF-02 | 接入 OpenAPI 类型生成 | `src/api/schema.d.ts`、`pnpm gen:api` 脚本 | SKF-01 | 1.0 | `pnpm gen:api` 产物入库且与 `backend/openapi.json` 同步；CI 校验漂移 |
| SKF-03 | 封装 API 客户端 | `src/api/client.ts` | SKF-01 | 1.5 | 错误按 `error.code` 归一；401 自动刷新令牌、刷新失败登出；request_id 进 toast 与日志 |
| SKF-04 | 建立状态层 | `src/store/{auth,tenant,ui,jobDraft}.ts` | SKF-03 | 1.0 | 令牌存 sessionStorage；切租户清 QueryClient 缓存；向导草稿刷新不丢 |
| SKF-05 | 建立路由表与三级守卫 | `src/app/router.tsx`、`src/app/guards.tsx` | SKF-04 | 1.5 | 未登录跳登录页并带 redirect；跨租户访问回默认租户；无权限进 403 页 |
| SKF-06 | 实现双布局与导航 | `src/app/layouts/{Portal,Admin}.tsx`、`src/app/menus.ts` | SKF-05 | 1.5 | 侧栏菜单按能力集合生成；顶栏可切租户并提示切换后缓存已清 |
| SKF-07 | 建立主题与密度规范 | `src/styles/`、`src/constants/theme.ts` | SKF-01 | 1.0 | 主色 `#1668dc`；表格默认 middle、密度可切；暗色跟随系统可覆盖 |
| SKF-08 | 接入路由级错误边界 | `src/components/common/ErrorBoundary.tsx` | SKF-05 | 0.5 | 单页异常只影响该页，错误里带 request_id 可复制 |
| SKF-09 | 配置 Nginx 与 dev proxy | `deploy/nginx/`、`vite.config.ts` 的 proxy | SKF-01 | 0.5 | dev 代理 `/api` 到本地后端；生产配置 SPA fallback 与 CSP 头 |

### 3.2 API · 接口层（5 人日）

| ID | 任务 | 产物 | 依赖 | 估算 | DoD |
| --- | --- | --- | --- | --- | --- |
| API-01 | 抽取各域接口函数 | `src/api/{auth,projects,jobs,batches,catalog,usage,quotas,groups,files,artifacts,admin}.ts` | SKF-03 | 2.0 | 每个函数有入参/出参类型，引用 schema.d.ts |
| API-02 | 封装 Query hooks | `src/api/hooks/*.ts` | API-01 | 2.0 | key 统一带租户前缀；轮询策略符合 §2.3 |
| API-03 | 文件上传与下载封装 | `src/api/files.ts` | API-01 | 1.0 | 先申请预签名地址再直传；失败可重试；下载不落盘 |

### 3.3 AUTH · 认证（3 人日）

| ID | 任务 | 产物 | 依赖 | 估算 | DoD |
| --- | --- | --- | --- | --- | --- |
| AUTH-01 | 实现登录页 | `src/features/auth/LoginPage.tsx` | SKF-05, API-01 | 1.0 | 登录成功取 `auth/me` 落 store；失败展示后端错误文案；支持回跳 redirect |
| AUTH-02 | 实现登出与改密 | `src/features/auth/ChangePasswordPage.tsx` | AUTH-01 | 1.0 | 登出清空本地状态；改密成功后强制重新登录 |
| AUTH-03 | 实现 403 / 404 页面 | `src/features/auth/{Forbidden,NotFound}Page.tsx` | SKF-05 | 1.0 | 403 区分"平台管理员缺数据授权"与普通越权 |

### 3.4 PRJ · 项目与课题组（5 人日）

| ID | 任务 | 产物 | 依赖 | 估算 | DoD |
| --- | --- | --- | --- | --- | --- |
| PRJ-01 | 实现项目列表与创建 | `src/features/projects/ProjectListPage.tsx` | API-02 | 1.0 | 列表按可见项目过滤；创建后可跳转详情 |
| PRJ-02 | 实现项目详情 | `src/features/projects/ProjectDetailPage.tsx` | PRJ-01 | 1.0 | 概览展示任务数、产物数、成员 |
| PRJ-03 | 实现项目成员管理 | `src/features/projects/ProjectMembersPanel.tsx` | PRJ-02 | 1.0 | 增删成员、改角色；无 PROJECT_ADMIN 权限时只读 |
| PRJ-04 | 实现跨组共享面板 | `src/features/projects/ProjectSharePanel.tsx` | PRJ-02 | 1.0 | 授权与撤销课题组；只授到项目粒度 |
| PRJ-05 | 实现课题组列表与详情 | `src/features/groups/*` | API-02 | 1.0 | 组员增删；组长可见本组项目 |

### 3.5 CAT · 软件目录（2.5 人日）

| ID | 任务 | 产物 | 依赖 | 估算 | DoD |
| --- | --- | --- | --- | --- | --- |
| CAT-01 | 实现软件目录列表 | `src/features/catalog/CatalogPage.tsx` | API-02 | 1.0 | 按类别分组与搜索；未授权商业软件显式标注「未授权」且不可选 |
| CAT-02 | 实现软件详情与模板入口 | `src/features/catalog/ApplicationDetailPage.tsx` | CAT-01 | 1.5 | 展示版本、资源范围与可用模板；「用此模板新建任务」跳转向导并带入模板 |

### 3.6 JOB · 任务（14 人日）

| ID | 任务 | 产物 | 依赖 | 估算 | DoD |
| --- | --- | --- | --- | --- | --- |
| COM-01 | 实现状态标签与色板 | `src/components/common/StatusTag.tsx`、`src/constants/status.ts` | SKF-07 | 0.5 | 13 个任务状态色值固定且配图标与文字（不单靠颜色） |
| JOB-01 | 实现任务列表 | `src/features/job-center/JobListPage.tsx` | COM-01, API-02 | 2.0 | 按项目 + 状态筛选；游标分页；活跃任务轮询且页面隐藏时暂停；空态与错误态分开 |
| JOB-02 | 实现向导 Step1–2（项目 / 软件模板） | `src/features/job-create/steps/StepProject.tsx`、`StepTemplate.tsx` | CAT-02 | 1.5 | 项目下拉只列可见项目；模板显示参数项、资源范围、必需输入；未授权模板禁用并给出原因 |
| JOB-03 | 实现向导 Step3（参数与文件） | `src/features/job-create/steps/StepInputs.tsx`、`src/components/forms/ParameterForm.tsx` | JOB-02, API-03 | 2.0 | 由模板 JSON Schema 动态渲染 number/integer/enum/boolean/string；越界给字段级错误；文件直传后拿到产物 ID |
| JOB-04 | 实现向导 Step4（资源规格与配额） | `src/features/job-create/steps/StepResources.tsx`、`src/components/forms/ResourceSlider.tsx` | JOB-03 | 1.5 | 滑块与数字联动；实时显示配额余量；超限禁用提交并标红 |
| JOB-05 | 实现向导 Step5（确认与提交） | `src/features/job-create/steps/StepConfirm.tsx`、`src/features/job-create/JobCreatePage.tsx` | JOB-04 | 1.5 | 汇总展示；幂等键存草稿、重试复用同一键；成功后跳详情；422 按错误码跳回对应步骤 |
| JOB-06 | 实现任务详情-概览 | `src/features/job-center/JobDetailPage.tsx`（概览 Tab） | JOB-01 | 1.0 | 参数快照、输入清单（含 sha256）、资源规格、时间戳、结果摘要卡（依赖 BE-RES-01） |
| JOB-07 | 实现任务详情-时间线 | `src/features/job-center/TimelinePanel.tsx` | JOB-06 | 1.0 | 状态迁移节点、触发方、耗时区间；失败节点展开显示原因 |
| JOB-08 | 实现任务详情-产物与日志 | `src/features/job-center/ArtifactsPanel.tsx`、`src/components/log/LogViewer.tsx` | JOB-06, API-03 | 1.5 | 产物按类型分组并可下载；日志虚拟滚动 + 关键字高亮 + 跟随尾部 |
| JOB-09 | 实现任务详情-Attempt 历史 | `src/features/job-center/AttemptsPanel.tsx` | JOB-06 | 0.5 | 列出各次尝试的状态、退出码、失败类别与时间；明确区分「本次尝试」与「任务整体」 |
| JOB-10 | 实现取消与重试 | `src/features/job-center/JobActions.tsx` | JOB-01 | 1.0 | 取消乐观更新为 CANCELLING，失败回滚；重试成功后跳新尝试 |
| JOB-11 | 实现结果下载 | `src/features/job-center/DownloadResultButton.tsx` | API-03 | 0.5 | 走预签名 URL；无权限条目单独标注原因，不整批失败 |

### 3.7 BAT · 批量计算（4.5 人日）

| ID | 任务 | 产物 | 依赖 | 估算 | DoD |
| --- | --- | --- | --- | --- | --- |
| BAT-01 | 实现批次列表与详情 | `src/features/batch/BatchListPage.tsx`、`BatchDetailPage.tsx` | API-02 | 1.5 | 计数卡 + 进度条 + 分片状态分布；分片表复用任务表格 |
| BAT-02 | 实现创建批次（三种参数来源） | `src/features/batch/BatchCreatePage.tsx` | JOB-05 | 2.0 | 参数网格 / 参数文件 / 结构集合三种来源；预览总数与前 20 行；并发上限带超限原因 |
| BAT-03 | 实现批次汇总、导出与失败重试 | `src/features/batch/BatchSummaryPanel.tsx` | BAT-01 | 1.0 | 汇总与失败原因导出 CSV；失败项可重试；成功结果可打包下载 |

### 3.8 USG · 用量与成本（4 人日）

| ID | 任务 | 产物 | 依赖 | 估算 | DoD |
| --- | --- | --- | --- | --- | --- |
| USG-01 | 实现用量统计页 | `src/features/usage/UsagePage.tsx`、`src/components/charts/*` | API-02 | 2.0 | 指标卡 + 趋势折线 + 项目占比 + Top10；明细表可导出 CSV |
| USG-02 | 实现成本视图 | `src/features/usage/CostPanel.tsx` | USG-01 | 1.0 | 与用量同一时间窗；逐条对应核时与金额；与用量页数字口径一致 |
| USG-03 | 实现工作台概览 | `src/features/dashboard/DashboardPage.tsx` | JOB-01, USG-01 | 1.0 | 活跃任务、配额余量、最近批次与用量的入口卡 |

### 3.9 ADM · 管理后台（8 人日）

| ID | 任务 | 产物 | 依赖 | 估算 | DoD |
| --- | --- | --- | --- | --- | --- |
| ADM-01 | 实现租户管理 | `src/features/admin/TenantsPage.tsx`、`TenantDetailPage.tsx` | API-02 | 1.5 | 创建/编辑租户；成员与角色；数据授权带有效期 |
| ADM-02 | 实现集群与资源池 | `src/features/admin/ClustersPage.tsx` | ADM-01 | 1.5 | 集群卡片（状态、心跳、Executor 令牌重置）；资源池增删改 |
| ADM-03 | 实现配额管理 | `src/features/admin/QuotasPage.tsx` | ADM-01 | 1.0 | 六个维度可改；改动写审计 |
| ADM-04 | 实现单价簿管理 | `src/features/admin/PriceBooksPage.tsx` | ADM-01 | 1.0 | 已激活价簿只读，需新建版本 |
| ADM-05 | 实现模板发布 | `src/features/admin/TemplatesPage.tsx` | CAT-01 | 1.0 | 参数 Schema 表单化编辑；发布后不可改 |
| ADM-06 | 实现审计日志 | `src/features/admin/AuditPage.tsx` | ADM-01 | 1.0 | 按动作/时间筛选；详情抽屉展示完整 JSON |
| ADM-07 | 实现课题组管理（管理端） | `src/features/admin/GroupsAdminPage.tsx` | PRJ-05 | 0.5 | 租户管理员可建组与调整组长 |
| ADM-08 | 实现平台设置页 | `src/features/admin/PlatformSettingsPage.tsx` | ADM-01 | 0.5 | 汇总入口，链到各管理页 |

**合计约 55 人日**（含 §1.1 的后端接口 0.5 人日）。

---

## 4. 里程碑与并行策略

| 里程碑 | 任务 | 人日 | 完成判据 |
| --- | --- | --- | --- |
| **F1 骨架** | SKF-01~09、API-01~03、AUTH-01~03 | 17 | 能登录、能切租户、页面框架与守卫就位、类型生成与后端契约同步 |
| **F2 目录与项目** | PRJ-01~05、CAT-01~02 | 7.5 | 能建项目、能浏览软件与模板 |
| **F3 任务闭环** | COM-01、JOB-01~09 | 10 | 能走完向导提交任务并看到状态、事件与产物 |
| **F4 交互补齐** | JOB-10~11、BE-RES-01 | 2 | 取消/重试可用，结果可下载，解析结果卡可见 |
| **F5 批次与配额** | BAT-01~03、USG-03 | 6.5 | 能建批次并跟进进度，配额余量可见 |
| **F6 用量与成本** | USG-01~02 | 3 | 用量与成本逐条对得上 |
| **F7 管理后台** | ADM-01~08 | 8 | 平台管理员能管租户、集群、配额、价簿、模板与审计 |

**并行策略**：F1 完成后即可并行——F2（项目/目录）、F3 前半（列表/向导）、F5（批次）、
F7（管理端）四条线文件不重叠。F3 后半（详情页）依赖列表与向导产出的路由与 hooks。

**关键路径**：SKF-01 → SKF-03 → API-01 → API-02 → JOB-01 → JOB-05。

---

## 5. 暂缓项（本期不做）

| 项 | 触发条件 |
| --- | --- |
| OIDC / SSO 登录 | 后端接入 OIDC |
| 全局任务监控页（`/admin/jobs`） | 后端补跨租户任务查询接口 |
| 任务列表按软件 / 名称 / 集群筛选 | 后端给 `GET /jobs` 补筛选参数 |
| 日志服务端 tail / grep 增量拉取 | 日志量大到一次性下载不可接受 |
| SSE 推送替代轮询 | 需要后端长连接事件流 |
| 暗色模式以外的皮肤定制 | 无 |
| 移动端适配 | 无 |

---

## 6. 当前进度

| 阶段 | 状态 | 说明 |
| --- | --- | --- |
| 契约核对 | ✅ 完成 | 见 §1 |
| F1 骨架 | ✅ 完成 | Vite + React 18 + TS strict + AntD 5 + Router 6 + Query v5 + Zustand 5；类型由 `openapi-typescript` 从后端契约生成（75 paths） |
| F2 目录与项目 | ✅ 完成 | 项目列表/详情、成员、共享；软件目录与应用详情 |
| F3 任务闭环 | ✅ 完成 | 列表、详情（概览/时间线/产物/尝试）、五步提交向导 |
| F4 交互补齐 | ✅ 完成 | 取消/重试、结果卡、产物下载（BE-RES-01 已由后端补齐 `GET /jobs/{id}/results`） |
| F5 批次与配额 | ✅ 完成 | 批次列表/创建/详情、配额余量 |
| F6 用量与成本 | ✅ 完成 | 用量与成本页（含 echarts 图表） |
| F7 管理后台 | ✅ 完成 | 租户、集群与资源池、配额、价簿、模板、审计、平台设置 |
| 补做 | ✅ 完成 | 科研数据检索页、课题组管理页（此前为占位） |

**校验状态**：`pnpm typecheck` 通过、`pnpm lint` 无告警、`pnpm build` 通过。

### 6.1 浏览器实测发现的缺陷（已修）

单跑 typecheck 与 lint 抓不到这些——它们只在真实交互时暴露。已用 Playwright 驱动真实浏览器逐页走查并修复：

| # | 现象 | 根因 | 修复 |
| --- | --- | --- | --- |
| D1 | 刷新页面即被踢回登录页 | 令牌在 sessionStorage、身份在内存 store，刷新后 store 为空，守卫直接判未登录 | 加会话引导：启动时拿令牌问一次 `/auth/me`，守卫在判定完成前不跳转 |
| D2 | 用量页疯狂重取 `/usage` | 每次渲染重算 `dayjs()`，query key 里的时间戳每次都变 | 时间窗用 `useMemo` 固定 |
| D3 | 模板参数表单渲染为空 | 前端按 `spec.properties` 读，后端结构是 `spec.parameters`（JSON Schema）+ `spec.defaults` | 新增 `parseTemplateSpec` 统一解析，四处调用点全部改用 |
| D4 | 参数在切到下一步后丢失 | 表单项随步骤卸载，`getFieldsValue()` 只返回仍注册的字段 | 参数表单独立成 Form，值实时回传给草稿 |
| D5 | 资源规格页「下一步」永远禁用 | `canNext` 只对前 3 步有定义 | 第 4 步放行，资源合法性交后端校验 |
| D6 | 模板没声明 `required_inputs` 时文件永远传不上去 | 角色列表为空 → 选不出角色 → 上传器禁用 | 增加自定义角色输入 |
| D7 | 批次提交被后端 422 挡回 | 网格取值都是字符串，模板要求 `integer` | 按 JSON Schema 类型转换取值 |
| D8 | 配额页报 404 | 租户未配过额度时后端返回 404，前端当成错误 | 404 当作「未配置」，表单填 0 |
| D9 | rc-field-form 未连接告警 | 渲染期直接读 `form.getFieldValue()`，此时 Form 尚未挂载 | 改用组件状态 |

### 6.2 本期遗留

| 项 | 说明 |
| --- | --- |
| 前端单测 | 尚无用例（vitest 已装好并配好 `src/test/setup.ts`），待补 |
| 浏览器回归脚本 | 实测脚本是一次性跑的，未纳入仓库 |
| 代码分包 | 单 chunk 2.6 MB，Vite 已提示超限；后续按路由懒加载拆包 |
| 任务执行链路 | 需部署 Executor 与 Scheduler 才能跑完整个任务；本期只验证到提交与入队 |


