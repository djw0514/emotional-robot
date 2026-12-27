# Emotional Robot 心伴

文档中的域名、设备标识、局域网地址及安装目录均使用示例或占位符；使用时替换为自己的配置。真实部署信息、凭据和验收原始记录保存在忽略入库的本机私有目录中。

面向华为手机的鸿蒙原生 AI 陪伴应用。目标系统已确定为 **HarmonyOS 7.0.0**，模型服务采用 **DeepSeek**。

当前已实现可运行的 Python 后端和鸿蒙 ArkTS 客户端，支持文字流式对话、会话持久化、记忆管理、角色卡、关键词世界书和统一提示词组装。客户端当前界面使用独立连接页和聊天、记忆、角色、设置四个入口。手机竖屏时导航在底部，横屏和宽窗时切换到左侧。

2026 年 11 月 3 日已完成演示模式的 13 项手机检查，包括中文聊天、跨会话记忆、纠错、候选确认、删除后不再召回、停止、后台恢复和服务恢复后的重试。后续已接通真实 DeepSeek，并增加每用户独立 Key；最新签名包已更新安装、启动并连接独立账号，手机个人 Key 设置页及已配置状态验证通过。11 月 4 日已部署公网服务 `https://robot.example.com/robot`，迁移原账号、记录及加密个人 Key，并验证可信 HTTPS、原账号鉴权和真实模型流式完成。用户确认手机改用公网地址、拔掉 USB 后，Wi-Fi 和移动流量均收到完整回复；服务器核对两条手机消息均已完成。详细结果见[SDK 与真机验收记录](docs/sdk-setup.md)。

## 按步骤实施

2026 年 12 月 21 日，联网查询与隐私加固已在代码中实现，尚未部署。更新后端前先看 [v9 升级步骤](docs/operations.md#v9-联网来源与隐私保护)，尤其是原有主密钥的迁移。语音和形象仍在[后续优化日程](docs/implementation-plan.md#后续优化日程)中。

## 向角色提问

连到新版服务后，可以直接说「白羽，帮我搜索一下本周轮渡时刻」。手机在发送前本地识别出「本周轮渡时刻」，选择「仅聊天」可取消这次查询。问「你能搜索吗」或说「不要搜索」不会触发查询。支持灵幻新隆、艾拉、鸣濑白羽和自定义角色。

| 发送方式 | 行为 |
| --- | --- |
| 普通 | 默认不开放模型自主联网。明确要求搜索时直接查一次，旧客户端也可以发 `/搜 关键词`。 |
| 本次搜索 | 手动指定搜索词，下一条回到普通聊天。 |
| 自动联网 | 只对当前会话启用。明确搜索请求直接查，其他问题由模型决定是否搜索或阅读所给的公开 HTTPS 链接。 |
| 本次无痕 | 当前服务需支持此功能。关闭联网，不保留提问和回复正文，不写入记忆或剧情。仍会把问题和角色卡交给模型，请勿输入凭据。 |

联网问答会留在聊天历史中，生成请求只用角色卡、本条问题与本次取得的资料。不会附带其他聊天、现实记忆、个人资料、场景或剧情约定，也不自动整理进记忆。新手机可以查看来源卡片，旧端的文字指令会在回复下方附上参考链接。**旧后端会把无痕指令当普通消息，请先更新后端并确认新客户端显示「本次无痕」。**

需要使用官方 DeepSeek 的 `deepseek-flash` 和账号自己的 Key。明确查询调用 [Search API](https://api-docs.deepseek.com/zh-cn/guides/search/)，按当前定价每千次成功且非空的查询 5 元，回答另计模型用量。由模型决定使用的[联网工具](https://api-docs.deepseek.com/zh-cn/guides/web_tools/)按模型用量计费。详情见[联网与隐私说明](docs/web-chat.md)。

逐步操作、验收条件和当前状态见[实施清单](docs/implementation-plan.md)。演示模式手机业务流程、真实 DeepSeek 流式回复、记忆抽取及个人 Key 页面已有验收记录。2026 年 11 月的公网核验覆盖 v6、30 个接口路径、原账号、历史及当时的两张预置卡。新增的白羽需要更新后端或手动导入。

2026 年 11 月 4 日已实现角色卡六字段编辑和选择、关键词世界书、本轮使用记录、Persona、会话场景、V2 JSON 核心子集导入导出，以及单条消息、会话和全部聊天的手动删除。PromptBuilder 统一控制上下文预算，配置变更使过时请求失效；主题补召回、带来源的抽取式滚动摘要和有期限的角色语气状态也已接入。具体边界见[整合架构设计](docs/architecture/memory-management.md#2026-年-11-月-4-日整合设计)。

## 内置角色

在“角色 → 角色卡”选择一位角色，点“开始聊天”。新账号默认打开**灵幻新隆**。更新后端后，已有账号下次认证时会补齐新预置，保留原来的默认选择、角色编辑和历史。删除或归档的预置不会自动重建。

| 角色 | 聊天场景 | 可导入的 V2 文件 |
| --- | --- | --- |
| 灵幻新隆（默认） | 《灵能百分百》咨询所的一次闲聊 | [reigen.v2.json](assets/characters/reigen.v2.json) |
| 艾拉 | 《可塑性记忆》工作间歇的茶水桌 | [isla.v2.json](assets/characters/isla.v2.json) |
| 鸣濑白羽 | 《夏日口袋》鸟白岛的傍晚，在树荫下聊聊今天 | [shiroha.v2.json](assets/characters/shiroha.v2.json) |

每张卡含六个可编辑字段。灵幻和艾拉各有 7 条世界书设定。[白羽 3.0 的世界书](docs/shiroha.md)有 46 条日常设定和 22 条默认停用的篇章设定。开场白和十组示例使用原创中文。试着问她“去粗点心店找苍，还是去蓄水池坐坐？”，再到“会话选项 → 本轮使用”查看命中的条目。[角色资料说明](services/api/src/emotional_robot/presets/SOURCES.md)列出了资料来源与原创范围。

三张卡初始均为 `roleplay`，不读写现实长期记忆。若要使用现实记忆，请在角色页关闭“角色扮演模式”并新建会话。已有会话保持原模式。已发放的卡保留原内容。旧版白羽用户可导入新版 JSON，得到独立副本。

**跨会话剧情默认关闭。** 例如，选择白羽，进入「会话选项 → 剧情与关系 → 开启剧情延续」。聊到一个共同约定并收到完整回复后，点「从本次会话中选择原文」，确认内容和有效期再保存。在同一账号下新开白羽的扮演会话即可延续这条约定。「本轮使用」会显示实际采用的约定数量和未采用原因。普通会话场景仍只属于当前会话。

剧情页可以暂停、纠错、删除约定，或单独重置互动次数。原聊天记录仍可见。改写、删除或到期的约定会退出模型上下文，相关原文和该角色以往的扮演回复也不再用于后续生成。**删除聊天或现实记忆的影响更广**，会清空账号内所有角色的历史助手回复，操作前请核对弹窗中的数量。

## 后端与记忆检索

2026 年 11 月 4 日的角色后端发布将数据库从 v4 升级到 v6，保留了原账号、聊天、记忆和加密个人 Key。发布历史和新预置的检查方式见[运维指引](docs/operations.md#默认角色与上下文配置)。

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

在[本机接口文档](http://127.0.0.1:8000/docs)的 Authorize 中输入演示口令即可测试对话和记忆流程，无需模型 Key。

**示例口令 `local-demo-change-me` 是公开的，只用于本机回环测试。** 更换 `ROBOT_DEMO_TOKEN` 并重启后，服务只接受当前配置的演示口令，旧演示数据仍保留在原账号。对外提供服务时请设置 `ROBOT_DEMO_MODE=false`，为每位用户单独签发口令。文档里的 `robot.example.com` 是示例域名，连接时请填写自己的服务地址。

## 使用 DeepSeek

后端选择模型，并关闭共享演示账号：

```dotenv
ROBOT_PROVIDER=compatible
ROBOT_DEMO_MODE=false
ROBOT_MODEL_BASE_URL=https://api.deepseek.com
ROBOT_MODEL_NAME=deepseek-flash
```

重启后端，用 `robot create-user --name 用户名` 为每人签发独立连接口令。手机进入“设置”，连接自己的账号，再在“我的 DeepSeek API Key”区域输入并验证保存。换账号先点“断开”。模型名称依据[官方 Chat Completions 文档](https://api-docs.deepseek.com/api/create-chat-completion/)。

个人 Key 只用于该账号的聊天、联网查询和后台记忆抽取。没有个人 Key 时不会回退使用服务端公共 Key。Key 在后端加密保存，接口只返回配置状态。手机不持久化 Key，提交、切后台或断开时清空输入。新版手机仅允许 HTTPS 或本机回环连接，开发期可使用 USB 转发。演示账号不能配置个人 Key。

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

本地合成开发集包含 20 条事实、100 个检索问题。检索脚本已统一使用写入时的角色 UUID，核验候选及索引，并单列关键词降级。旧版的关键词 51/60 和混合 96/99 为[历史首条与前五命中数](evals/baseline-summary.json)。修正范围后，关键词复测为 52/61，真实嵌入模型尚待同批复测。运行方式与可比范围见[评测说明](evals/README.md)。

## 鸿蒙客户端

用支持 HarmonyOS 7 SDK 的 DevEco Studio 打开 [apps/harmony](apps/harmony)。连接页填写服务地址和独立口令，个人 API Key 在设置页单独管理。聊天页可以直接切换角色、新建对话或打开历史。场景、剧情与关系、本轮使用、刷新和消息管理收在右上角的“会话选项”里。操作说明见[客户端运行指引](apps/harmony/README.md)。

此前版本通过 OpenHarmony API 26 隔离构建和预览检查。第三、四阶段已验证客户端页面逻辑，原生编译、签名和设备验证仍待完成。见[真机验收清单与历史构建记录](docs/sdk-setup.md#三四阶段真机验收清单)。

## 检查与测试

```powershell
npm.cmd ci --ignore-scripts --no-audit --no-fund
powershell -ExecutionPolicy Bypass -File scripts/test.ps1
.\.venv\Scripts\python.exe scripts/smoke.py
# 单独复现完整聊天与记忆流程（临时数据库、随机端口，不修改现有会话）
.\.venv\Scripts\python.exe scripts/acceptance.py
```

测试覆盖用户隔离、角色隔离、跨会话召回、暂停记忆、纠错冲突、来源追溯、删除后重放、生成中删除、后台任务恢复、DeepSeek 接口行为和流式事件分包。`smoke.py` 会临时启动本机 HTTP 服务，完成检查后退出，不调用外部模型。

`test.ps1` 会检查 Python 代码，运行后端测试、客户端网络与页面状态回归，以及 `acceptance.py` 的 10 项 HTTP 验收。验收脚本使用独立演示后端，覆盖中文流、跨会话召回、候选确认、纠错、删除和断连恢复。它输出 JSON，失败时返回非零。PostgreSQL 专项需要配置独立的 `ROBOT_TEST_POSTGRES_URL`。

运行 `npm.cmd test` 可单独检查客户端。测试直接调用 ArkTS 页面的方法，用模拟网络回调验证流式重试、账号和角色切换、记忆纠错、资料刷新与窗口尺寸变化等行为。界面布局与真机交互须另外验收。

真实 DeepSeek 回答评测已运行 20 轨迹、100 题。混合检索保留 94 题完整回答，剩余 6 题在最后补跑时收到 402 余额不足，已停止新增模型调用；回答覆盖不等于质量通过率。结果、残余问题与费用估算边界见 [评测说明](evals/README.md) 和 [公开摘要](evals/dialogue-baseline-summary.json)。

## 数据与用户

开发数据库保存在忽略入库的 `data/private/robot.db`。演示模式只用于本地验证。多人使用时关闭演示账号，并为用户分别签发连接口令：

```powershell
# 在 .env 中设置 ROBOT_DEMO_MODE=false 后执行
.\.venv\Scripts\python.exe -m emotional_robot.cli create-user --name 你的名字
```

命令只在创建时显示新口令，数据库保存其哈希。手机端目前只在内存中保留口令，重启后需重新输入。

**删除范围**　当前服务端在删除单条消息、当前会话或忘记一条记忆时，会同时清空这个账号下所有角色、所有会话中已有的助手回复，避免旧回复再次带出已删内容。关联的来源、同源记忆、摘要、索引和缓存也会清理。清空聊天会保留角色卡、世界书、聊天资料和独立手动记忆。恢复旧备份时会重放独立删除日志，备份文件与 SQLite WAL 仍需另行管理。

数据库使用 Alembic 迁移。新 SQLite 快照采用独立密钥加密，恢复需要原密钥、对应清单和最新删除账本，输出到新文件。在线聊天数据库仍需存储卷加密保护。详见[数据运维指引](docs/operations.md#快照与恢复)。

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
