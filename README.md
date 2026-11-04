# Emotional Robot 心伴

文档中的域名、设备标识、局域网地址及安装目录均使用示例或占位符；使用时替换为自己的配置。真实部署信息、凭据和验收原始记录保存在忽略入库的本机私有目录中。

面向华为手机的鸿蒙原生 AI 陪伴应用。目标系统已确定为 **HarmonyOS 7.0.0**，模型服务采用 **DeepSeek**。

当前已实现可运行的 Python 后端和鸿蒙 ArkTS 客户端，支持文字流式对话、会话持久化、记忆管理、角色卡、关键词世界书和统一提示词组装。客户端此前已在 API 26 手机上安装运行；本轮角色管理新版已完成检查和签名构建，尚未安装到手机。

2026 年 11 月 3 日已完成演示模式的 13 项手机检查，包括中文聊天、跨会话记忆、纠错、候选确认、删除后不再召回、停止、后台恢复和服务恢复后的重试。后续已接通真实 DeepSeek，并增加每用户独立 Key；最新签名包已更新安装、启动并连接独立账号，手机个人 Key 设置页及已配置状态验证通过。11 月 4 日已部署公网服务 `https://robot.example.com/robot`，迁移原账号、记录及加密个人 Key，并验证可信 HTTPS、原账号鉴权和真实模型流式完成。用户确认手机改用公网地址、拔掉 USB 后，Wi-Fi 和移动流量均收到完整回复；服务器核对两条手机消息均已完成。详细结果见[SDK 与真机验收记录](docs/sdk-setup.md)。

## 按步骤实施

逐步操作、验收条件和当前状态见[实施清单](docs/implementation-plan.md)。演示模式手机业务流程、真实 DeepSeek 流式回复、记忆抽取及个人 Key 页面已有验收记录。本轮角色后端已发布到上述公网服务，运行 v6、30 个接口路径；原账号、历史和两张预置卡的公网核验通过。本轮没有发起真实模型请求，新角色手机页面尚未实机验收。

2026 年 11 月 4 日已实现角色卡六字段编辑和选择、关键词世界书、本轮使用记录、Persona、会话场景、V2 JSON 核心子集导入导出，以及单条消息、会话和全部聊天的手动删除。PromptBuilder 统一控制上下文预算，配置变更使过时请求失效；主题补召回、带来源的抽取式滚动摘要和有期限的角色语气状态也已接入。具体边界见[整合架构设计](docs/architecture/memory-management.md#2026-年-11-月-4-日整合设计)。

默认角色为**灵幻新隆**，提供六个核心字段、原创开场白和示例对话，以及 7 条世界书。资料依据[动画官方网站](https://mobpsycho100.com/character/reigen/)，原作事实与原创聊天设计的区分见[角色资料说明](services/api/src/emotional_robot/presets/SOURCES.md)。可单独导入的文件为 [reigen.v2.json](assets/characters/reigen.v2.json)。默认使用 `roleplay`，不读写用户现实长期记忆；需要现实记忆时，在角色页关闭“角色扮演模式”并新建会话，旧会话的模式保持不变。

已新增《可塑性记忆》的**艾拉**作为内置可选角色，提供六个核心字段和 7 条世界书。资料依据[官方角色页](https://www.plastic-memories.jp/sp/character/02.html)，开场白和示例为原创，可移植文件为 [isla.v2.json](assets/characters/isla.v2.json)。艾拉与灵幻并列可选，升级保留用户当前默认选择和已有编辑。配套 v6 `CharacterPresetReceipt` 记录每个用户已获得的预置，即使用户随后删除角色也保留记录，避免重新生成。本机和公网均已备份并升级到 v6，已验证旧数据保留和两张卡各 7 条世界书。

11 月 4 日发布前的只读检查曾确认线上为 v4、缺少角色接口；随后已按用户要求完成后端重新部署，镜像为 `emotional-robot-api:20261104-140044`。本次以线上数据冷备后原地迁移，保留原账号、聊天、记忆和加密个人 Key；Caddy 容器保持原状。完整记录见[运维指引](docs/operations.md#2026-年-11-月-4-日角色后端重新部署)。

记忆检索已支持中文关键词与语义混合检索：本地中文模型无需收费接口，也可单独配置兼容的 embedding 服务。SQLite 使用精确余弦相似度，PostgreSQL 使用 pgvector。完整时间推理、语音、动画及 Mem0 对照实验仍在后续清单中。

## 启动后端

在仓库根目录使用 Python 3.12：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
.\.venv\Scripts\python.exe -m pip install -e . --no-deps
Copy-Item .env.example .env
.\.venv\Scripts\python.exe -m emotional_robot.cli serve
```

已有 `.env` 时保留原配置，不重复复制。当前工作区已创建 `.venv` 并安装依赖，也已准备忽略入库的 `.env`；可以直接运行最后一行。

接口文档：<http://127.0.0.1:8000/docs>。默认演示口令为 `local-demo-change-me`，在 Swagger 的 Authorize 中输入口令。演示模式无需模型 Key，主要用于检验对话和记忆流程。

## 使用 DeepSeek

后端选择模型，并关闭共享演示账号：

```dotenv
ROBOT_PROVIDER=compatible
ROBOT_DEMO_MODE=false
ROBOT_MODEL_BASE_URL=https://api.deepseek.com
ROBOT_MODEL_NAME=deepseek-flash
```

重启后端，用 `robot create-user --name 用户名` 为每人签发独立连接口令。手机进入“设置”，连接自己的账号，再在“我的 DeepSeek API Key”区域输入并验证保存。换账号先点“断开”。模型名称依据[官方 Chat Completions 文档](https://api-docs.deepseek.com/api/create-chat-completion/)。

每人的 Key 只用于自己的聊天和后台记忆抽取；没有个人 Key 时不会回退使用服务端公共 Key。Key 在后端加密保存，接口只返回配置状态；手机不持久化 Key，提交、切后台或断开时清空输入。保存与移除要求 HTTPS，开发期允许 USB 回环连接。演示账号不能配置个人 Key，普通局域网 HTTP 不能提交 Key。

本机 `.env` 的 `ROBOT_MODEL_API_KEY` 仅供命令行连接检查和隔离评测使用，不再作为应用用户的默认 Key。配置后可运行以下命令，发起两次短请求验证流式回复和抽取；不会输出密钥或修改聊天数据库：

```powershell
.\.venv\Scripts\python.exe -m emotional_robot.cli check-model
```

个人密钥的加密文件与恢复要求见[数据运维指引](docs/operations.md)。配置无效或服务失败会明确报错，不会自动切回演示回复。

DeepSeek 产生的记忆候选需在管理页确认后才参与长期召回。演示模式只对称呼、居住地和喜恶做保守规则抽取；冲突事实也会进入待确认。

## 本地中文语义检索

当前工作区已下载并启用 `BAAI/bge-small-zh-v1.5` 中文模型，使用 CPU 生成 512 维向量。新环境按以下步骤准备：

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-semantic.lock
.\.venv\Scripts\python.exe -m emotional_robot.cli prepare-model
# 在 .env 中设置 ROBOT_EMBEDDING_PROVIDER=local，重启后端
.\.venv\Scripts\python.exe -m emotional_robot.cli reindex
```

`reindex` 为已有记忆创建后台索引任务，后端运行时会处理。模型不可用时查询会明确返回 `keyword_fallback`，不会把关键词匹配计作语义检索。DeepSeek 对话接口与 embedding 服务分开配置。

本地合成开发集包含 20 条事实、100 个检索问题：混合检索首条命中 96 题，前五条命中 99 题；关键词方案分别为 51 和 60 题。这是开发调参与回归结果，不能代替真实长期对话的独立评测。复现命令为 `.\.venv\Scripts\python.exe scripts/evaluate_retrieval.py`，摘要见 [评测记录](evals/baseline-summary.json)。

## 鸿蒙客户端

用支持 HarmonyOS 7 SDK 的 DevEco Studio 打开 [apps/harmony](apps/harmony)。操作说明见[客户端运行指引](apps/harmony/README.md)。页面包括聊天、历史会话、记忆管理、角色与世界书编辑、聊天资料和连接设置。

本机已接入 `<deveco-root>` 中的 DevEco Studio 26.0.0.865、API 26 SDK 26.0.0.105 和 Hvigor 6.26.9。构建脚本优先使用 Studio 自带的 Node 与 JDK。本轮 ArkTS 检查覆盖 6 个文件、0 错误，已生成 426,511 字节的 `apps/harmony/entry/build/default/outputs/default/entry-default-signed.hap`；ZIP 和字节码检查通过。本轮未进行新角色包的手机安装或界面验收，此前个人 Key 版本的手机验收记录继续保留。签名配置及联调步骤见[SDK 安装记录](docs/sdk-setup.md)。

## 检查与测试

```powershell
npm.cmd ci --ignore-scripts --no-audit --no-fund
powershell -ExecutionPolicy Bypass -File scripts/test.ps1
.\.venv\Scripts\python.exe scripts/smoke.py
# 单独复现完整聊天与记忆流程（临时数据库、随机端口，不修改现有会话）
.\.venv\Scripts\python.exe scripts/acceptance.py
```

测试覆盖用户隔离、角色隔离、跨会话召回、暂停记忆、纠错冲突、来源追溯、删除后重放、生成中删除、后台任务恢复、DeepSeek 接口行为和流式事件分包。`smoke.py` 会临时启动本机 HTTP 服务，完成检查后退出，不调用外部模型。

`test.ps1` 还会运行客户端网络回调和页面状态回归，以及 `acceptance.py` 的 10 项真实 HTTP 验收。后者覆盖中文流、跨会话召回、候选确认、纠错、删除和两种断连恢复，输出 JSON 并在失败时返回非零。它使用独立演示后端，不代替手机操作和真实模型评测。加入艾拉及 v6 后的完整检查为 198 项 Python 测试、52 项客户端测试、10 项 HTTP 验收通过；PostgreSQL 专项 1 项因本机无服务而跳过。两张 V2 预置卡均已在隔离后端验证导入；新 Python 安装包已核对包含角色素材和 v6 迁移。本轮未调用真实模型。

随后修正 Persona 的称呼保存：只修改描述时不把账号显示名确认为称呼，显式改名与清空仍生效。补充回归后，完整客户端套件 52 项通过，ArkTS 检查仍为 0 错误。

真实 DeepSeek 回答评测已运行 20 轨迹、100 题。混合检索保留 94 题完整回答，剩余 6 题在最后补跑时收到 402 余额不足，已停止新增模型调用；回答覆盖不等于质量通过率。结果、残余问题与费用估算边界见 [评测说明](evals/README.md) 和 [公开摘要](evals/dialogue-baseline-summary.json)。

## 数据与用户

开发数据库保存在忽略入库的 `data/private/robot.db`。演示模式只用于本地验证。多人使用时关闭演示账号，并为用户分别签发连接口令：

```powershell
# 在 .env 中设置 ROBOT_DEMO_MODE=false 后执行
.\.venv\Scripts\python.exe -m emotional_robot.cli create-user --name 你的名字
```

命令只在创建时显示新口令，数据库保存其哈希。手机端目前只在内存中保留口令，重启后需重新输入。

聊天页可删除单条消息、当前会话或全部聊天，角色卡、世界书及 Persona 独立保留。删除会先阻止内容继续使用，再清理来源派生记忆、摘要、索引和缓存回复。为防止助手回声再次带出已删内容，该用户其他会话的助手内容也可能被清理，同源记忆可能一起清除。独立删除日志会在恢复旧备份时重放；该流程不代表备份或 SQLite WAL 的安全擦除。

数据库已采用 Alembic 迁移，支持保留基线版本数据升级。SQLite 快照、恢复命令和删除日志的操作说明见[数据运维指引](docs/operations.md)。恢复要求原始删除日志与备份清单匹配，输出到新文件，不覆盖现有数据库。

PostgreSQL 部署准备见 [infra/compose.yaml](infra/compose.yaml)。在安装 Docker 后设置 `ROBOT_POSTGRES_PASSWORD`，再执行 `docker compose -f infra/compose.yaml up -d`；连接串使用 `postgresql+psycopg://robot:密码@127.0.0.1:5432/emotional_robot`。切换数据库不会自动迁移 SQLite 数据。本机尚未验证该部署。

Linux 单机部署说明见 [infra/README.md](infra/README.md)，默认关闭演示账号、使用个人 Key，并把 API 放在代理之后。上述公网服务已使用 SQLite、Docker 与可信 HTTPS 完成部署验收，本轮角色后端也已发布至 v6；PostgreSQL 部署和备份恢复仍待专门实测。

## 项目文档

| 文档 | 内容 |
| --- | --- |
| [实施清单](docs/implementation-plan.md) | 每步要做什么、验收什么、完成到哪里 |
| [GitHub 项目预研](docs/research/github-landscape-2026-11-01.md) | 15 个仓库的维护状态、许可证与选型依据 |
| [记忆管理设计](docs/architecture/memory-management.md) | 完整目标架构及当前实现差异 |
| [首版验证计划](docs/research/poc-plan.md) | 中文评测、性能与成本测量 |
| [仓库状态快照](docs/research/github-snapshot-2026-11-01.json) | 预研所用提交与许可证识别结果 |
| [API 契约](packages/contracts/openapi.json) | 从当前后端生成的 OpenAPI 定义 |
| [数据运维指引](docs/operations.md) | 数据库升级、索引重建、快照与删除日志恢复 |
| [中文检索样例](evals/chinese-retrieval.json) | 100 道人工合成的开发检索题 |

远程 `origin` 已关联 [djw0514/emotional-robot](https://github.com/djw0514/emotional-robot)，已推送 `main` 分支，后续按实施阶段保存独立提交。
