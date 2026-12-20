# 数据升级与记忆检索运行指引

当前支持单机 SQLite 的迁移、快照及删除日志恢复，支持本地中文 embedding 与 PostgreSQL 的 pgvector 查询。PostgreSQL 容器测试已加入 CI，本机因没有 PostgreSQL 或 Docker 尚未运行该项。

## 数据库迁移

应用启动会在数据库锁保护下执行 Alembic 升级，也可手动执行：

```powershell
.\.venv\Scripts\python.exe -m emotional_robot.cli migrate
```

`0001_baseline` 固定首次提交 `379b075` 的 8 张业务表；`0002_vectors_receipts` 增加向量表和删除重放回执；`0003_user_model_keys` 增加按用户存储的加密模型凭据；`0004_model_key_versions` 记录配置版本，阻止迟到的验证结果覆盖更新或删除；`0005_characters_context` 增加角色及版本、世界书和绑定、Persona、上下文版本、抽取式历史摘录和临时角色状态，并扩展会话、消息和生成记录。无版本标记的旧库只有在表、列、类型和空值约束完全匹配基线时才会纳入迁移；未知或不完整的结构会停止升级，不猜测版本。

升级已有数据库前先创建快照；新库可直接迁移。SQLite 使用写事务串行升级，PostgreSQL 使用事务级 advisory lock。PostgreSQL 需要已安装 pgvector 扩展，迁移账号需有创建扩展的权限。

此前本机已先创建 `data/private/backups/before-characters-20261104-010635.db` 及清单，再迁移至 v5 并启动后端；健康检查为 `compatible`、`demo_mode=false`、`hybrid`。随后本机和公网均已升级到 v6，记录见下文。两处数据不会自动同步，公网升级始终以线上实际数据备份和迁移，不能用开发快照覆盖上线后的聊天。

本轮新增 `0006_character_preset_receipts`：为每位用户记录内置预置的发放收据，角色删除后保留该记录。迁移为已初始化的 v5 用户补灵幻收据，即使其灵幻已被删除也不会重建；已存在对应预置角色时仅补收据，避免重复创建。后续认证时可补充艾拉，保留默认选择及用户编辑，并推进上下文版本。

本机升级前已创建 `data/private/backups/before-isla-20261104-214651.db` 及清单，确认没有待处理任务后迁移至 v6 并重启。健康检查正常，已验证艾拉与 7 条世界书加载、原默认选择及所有旧卡字段保留、聊天数量不变。完整回归为 198 项后端、52 项客户端、10 项隔离 HTTP 通过，PostgreSQL 专项 1 项跳过；新 wheel 已包含两张预置和 v6。记录见忽略入库的 `data/private/isla-release-check.json`，本轮未调用真实模型。公网后续升级结果见下文。

## 2026 年 11 月 4 日公网只读检查

以下为正式重新部署前，对服务器 `<server-host>:<ssh-port>` 的只读检查记录，已被下节新版发布结果取代：

| 项目 | 只读检查结果 |
| --- | --- |
| API 镜像 | `emotional-robot-api:20261103-160818` |
| 数据库迁移 | `0004_model_key_versions` |
| OpenAPI | 12 个路径；缺少角色、世界书、Persona 新接口 |
| 健康状态 | 正常，`compatible`、`demo_mode=false`、`keyword` |

检查当时公网服务正常运行，但未包含角色功能，因此判定需要发布新版 API 镜像并迁移数据库；仅重启旧容器不能补齐代码与接口。该次检查本身没有部署、迁移或重启线上服务，也没有发起真实模型请求。

线上已有部署后的新聊天。正式升级前，应从线上实际数据库创建一致性备份，保留删除账本和个人 Key 加密主密钥，再在现有持久数据目录上迁移。不能以开发机 `robot.db` 或旧迁移快照覆盖线上数据，也不能用旧删除账本替换当前账本。发布时保留可回退的旧镜像和升级前备份，并单独核验新版路由、迁移版本、原账号访问及已有数据保留；健康接口成功不代表新功能已经发布。

## 2026 年 11 月 4 日角色后端重新部署

经用户要求，已发布 `emotional-robot-api:20261104-140044`，镜像 ID 为 `sha256:e135e65adbf599bba8c21ac9832d777a6d15d812ca88d3e6544cc5cf0de29f58`。公网入口仍为 `https://robot.example.com/robot`，数据库为 `0006_character_preset_receipts`，OpenAPI 为 30 个路径；服务使用 `compatible`、`demo_mode=false`、`keyword`。仅更新 API，Caddy 仍为原容器，其他站点未操作；API 保持只读容器、`1000:1000` 用户和 `unless-stopped` 重启策略，内存观察值约 69.31 MiB / 384 MiB。

发布前先在禁止联网的隔离数据副本上演练 v4 至 v6 升级，核对 3 个用户的旧数据保留、两张预置及原有密钥解密。确认依赖声明及锁文件与旧版一致后，复用已验证运行环境，用新 wheel 经 `--no-index --no-deps` 替换后端包，离线 `pip check` 通过。源码归档已包含 `presets/*.json`、`presets/*.md` 和两次迁移。

正式切换先停止 API，冷备线上 `robot.db` 及清单、`deletion-ledger.sqlite`、`model-keys.key` 到服务器 `/opt/emotional-robot/backups/before-20261104-140044`；目录权限 700、文件权限 600。随后在原共享持久目录迁移并初始化现有用户的预置，未上传或覆盖为本机数据库。`current` 已指向新发布目录，旧镜像及发布目录保留。临时演练数据库及密钥副本已移除，验证报告保留为新发布目录的 `preflight-validation.json`。

可信 HTTPS 核验已通过：匿名业务请求返回 401、原账号鉴权、个人 Key 配置状态及 HTTPS 识别、原账号 2 个会话和 18 条消息正文哈希与冷备一致、原记忆及角色作用域保留，以及灵幻新隆和艾拉的六字段与各 7 条世界书。没有更换、写入或移除任何 Key，也没有发起真实模型请求；新角色手机页面尚未实机验收。机器记录为忽略入库的 `data/private/deployment/redeployment-report.json` 和 `redeploy-public-check.json`。

回退不能仅切回旧镜像：旧版不认识 v6 数据。准备的保护流程会先停止 API 并保存失败现场，再核对升级后是否有新写入；有新写入时阻止自动覆盖。确认可回退后才离线恢复 v4 冷备，并保留当前删除账本和主密钥。本次没有执行生产回滚或恢复演练。

## 默认角色与上下文配置

首次访问时按认证用户初始化独立角色及遗留 ID 映射。默认灵幻新隆使用 `roleplay`，附 7 条世界书；旧 `companion` 映射仍指向该用户的遗留现实陪伴角色。遗留初始化标志与逐预置收据防止重复播种，用户修改后的角色不会被升级覆盖。默认素材 `presets/reigen.json` 和来源说明随 Python 安装包分发；可移植文件为 [assets/characters/reigen.v2.json](../assets/characters/reigen.v2.json)。

艾拉为内置可选预置，使用 `roleplay` 并附 7 条世界书，与灵幻并列，不改变已有默认选择。后端资产为 `presets/isla.json`，可移植卡为 [assets/characters/isla.v2.json](../assets/characters/isla.v2.json)，资料依据[官方角色页](https://www.plastic-memories.jp/sp/character/02.html)，事实范围和原创聊天设计统一记在[角色资料说明](../services/api/src/emotional_robot/presets/SOURCES.md)。

鸣濑白羽是第三张内置卡。发布新后端时确认安装包包含 `presets/shiroha.json`，无需在 v6 之上增加数据库迁移。现有账号首次认证时，在用户锁内核对收据，仅补发缺失的预置。已有同一预置标识的卡只补收据。既有默认角色、手动导入的同名卡及其世界书都保留。新增卡会让该用户的上下文版本递增一次，已发放后重新登录不再递增。

可用隔离账号验证 `GET /v1/characters`，确认灵幻新隆为新账号唯一默认角色，白羽处于 `roleplay` 模式，绑定一本含 7 条目的世界书。已有账号应保留原默认选择。已归档或删除的预置不自动补发，需要新副本时可手动导入 [shiroha.v2.json](../assets/characters/shiroha.v2.json)。

角色扮演不读写现实记忆；修改角色默认模式后，新建会话才使用新模式。角色卡、世界书和 Persona 独立于聊天清理。`context_epoch` 与 `memory_epoch` 共同阻止旧请求重放和过时回复提交；修改设定后客户端收到 409 时应刷新并重新确认发送。

历史摘录只保存本会话的完整原话及源消息 ID，删除或纠错后失效，不调用模型。临时角色语气状态最长 1 小时，可重置，不是用户事实。配置和卡片导出可能包含用户自行填写的私密设定，按聊天数据相同方式保护；本轮默认卡资产不含账号口令或模型 Key。

## 用户模型 Key

真实模型服务使用 `ROBOT_PROVIDER=compatible`、`ROBOT_DEMO_MODE=false`。通过 `robot create-user` 为每人签发连接口令，用户在手机设置页配置自己的 Key。`GET /v1/model-settings` 只返回配置状态，`PUT` 先验证新 Key 再保存，失败保留原有配置，`DELETE` 只移除当前账号的 Key。验证期间若另一设备更改或移除 Key，较早的保存会返回 409，需要重新确认。已有会话和记忆不随 Key 删除。移除后的新请求和尚未开始的抽取任务不再使用该 Key；已开始处理并取得 Key 的请求或任务可能继续调用上游并完成。

数据库使用 Fernet 认证加密，并在密文中绑定用户 ID。主加密文件由首次保存生成，默认 `data/private/model-keys.key`，可用 `ROBOT_MODEL_KEY_FILE` 指定。限制该文件为服务账号可读，在 Windows 上同时配置目录 ACL；不要提交仓库或放入数据库快照。该方案保护单独泄漏的数据库，不防护拥有服务账号及主密钥文件的主机管理员。

Windows 开发机可运行 `powershell -ExecutionPolicy Bypass -File scripts/protect-private.ps1` 检查，添加 `-Apply` 收紧本工作区 `data/private` 和 `.env`。该脚本移除 `Users`、`Authenticated Users` 的宽泛授权，保留系统、管理员及受管工具身份，并给当前服务用户完整访问；不修改工作区外的路径。本机已执行，主加密文件、账号文件、数据库及 `.env` 均不再含这两个普通用户组的访问授权。生产服务使用不同 Windows 账号时，应以实际服务账号设置权限后再启动。

主密钥需要独立、安全备份；缺失时不会生成新密钥覆盖已有凭据。数据库恢复后必须使用匹配主密钥才能读取个人 Key。数据库快照可能包含此前配置的 Key 密文；若要彻底撤销某个 Key，应在模型供应商控制台撤销，应用内移除不等同于供应商撤销，也不覆盖旧快照。

Key 写入仅接受 HTTPS 或直接来自回环地址的请求，不根据 Host 或客户端自行提交的转发头放行。部署反向代理时，仅信任实际代理地址并由代理覆盖转发头；不要在不可信网络上启用无条件代理信任。普通用户不能选择模型服务地址，避免凭据被发送到任意主机。

`.env` 中 `ROBOT_MODEL_API_KEY` 仅用于 `robot check-model` 和显式真实评测，不作为用户缺省凭据。检查会发起两次短请求，输出脱敏诊断码；评测方法见 `evals/README.md`。

## 本地中文语义检索

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-semantic.lock
.\.venv\Scripts\python.exe -m emotional_robot.cli prepare-model
```

模型下载到 `data/private/models`；`prepare-model` 是显式下载入口。运行时只使用已缓存的模型，不在收到用户消息时自动下载。首次读取模型和 CPU 推理需要额外内存。

在 `.env` 中设置并重启：

```dotenv
ROBOT_EMBEDDING_PROVIDER=local
ROBOT_EMBEDDING_MODEL=BAAI/bge-small-zh-v1.5
ROBOT_EMBEDDING_DIMENSIONS=512
ROBOT_EMBEDDING_VERSION=1
```

已有记忆通过 `robot reindex` 排入后台任务。新增或确认的有效记忆自动排入索引任务，修订时立即去掉旧向量；任务写入前再次核实用户、状态、revision 和模型标识，避免慢任务写回旧内容。

模型标识包含服务类型、模型名、版本、维度与远端地址。更换模型或模型权重时修改 `ROBOT_EMBEDDING_VERSION` 并重新索引，不混用不同向量空间。若接其他 embedding 服务，单独配置 `ROBOT_EMBEDDING_BASE_URL`、`ROBOT_EMBEDDING_API_KEY`、模型名与维度，地址使用 HTTPS；不能把 DeepSeek 的对话地址当作 embedding 地址。

搜索结果中的 `mode` 为 `keyword`、`hybrid` 或 `keyword_fallback`。`/healthz` 中的检索模式只表示已配置的能力；是否成功使用模型以查询结果为准。索引任务失败可从 `/v1/tasks` 查看，并通过 `/v1/tasks/{id}/retry` 重试。

SQLite 在授权范围内计算精确余弦相似度，PostgreSQL 用 pgvector 的余弦距离算子查询。当前未引入 HNSW 近似索引，先保证小规模结果与权限过滤一致。混合排序以语义相似度为主，关键词作为少量加分，并补充已确认属性的主题候选；阈值默认 0.35，可通过 `ROBOT_SEMANTIC_MIN_SCORE` 调整。

## 快照与恢复

已有 SQLite 数据库可以在运行中创建一致性快照：

```powershell
.\.venv\Scripts\python.exe -m emotional_robot.cli backup --output data/private/backups/before-upgrade.db
```

命令同时生成 `.manifest.json` 清单，记录独立删除日志的身份。备份包含私人数据，应保存在 `data/private` 下，目标文件必须尚不存在。

恢复到新文件：

```powershell
.\.venv\Scripts\python.exe -m emotional_robot.cli restore --backup data/private/backups/before-upgrade.db --output data/private/restored.db
```

恢复会检查快照与清单、升级数据结构，并重放原始删除日志，清除备份之后被要求删除的正文、来源、版本、向量和缓存回复。日志现也支持没有关联记忆的消息和会话删除，相关历史摘录及旧生成记录一并失效，已删开场白不会重新初始化。完成后才将 `.env` 中的数据库地址切换为 `sqlite:///./data/private/restored.db` 并重启。

`ROBOT_DELETION_LEDGER_PATH` 默认指向 `data/private/deletion-ledger.sqlite`。保留该日志，不要用旧备份中的文件替换它；缺失或身份不匹配时，恢复命令会拒绝执行。该日志只记录用户及目标 ID，不存聊天正文。

日志先持久化，业务库再提交；启动时也会重放未应用的记录。重复重放通过回执避免再次清除删除操作之后产生的新回复。源消息和同源派生记忆会一起清理，旧抽取或索引任务不能重建已删内容。

消息、会话和全部聊天的清理先阻止使用，再清理派生记忆、历史摘录、索引及缓存。当前保守处理助手回声，因此该用户其他会话的助手正文也可能被清空；独立用户消息、手动记忆、角色卡、世界书和 Persona 不因这一步一并删除。前端确认框提示这一影响范围。删除记忆的后台任务流程继续保留，消息删除接口返回任务及清理计数。

此流程针对单机恢复，不代替操作系统安全擦除，也不能保证手工绕过恢复命令或丢失删除日志后的恢复。多节点部署需要共享的持久删除日志；PostgreSQL 的备份工具链和跨节点恢复演练仍待单独验收。

## 中文检索开发集

运行 `python scripts/evaluate_retrieval.py`，使用合成数据创建临时数据库，对比关键词与本地向量的混合检索。完整逐题记录写入忽略入库的 `evals/results`，公开摘要位于 `evals/baseline-summary.json`。

该集有 20 条人工事实、100 个改写问题，用于开发调参和回归。当前首条命中率为 96%，前五条命中率为 99%；关键词方案分别为 51% 和 60%。测试是本地串行、模型已缓存的检索检查，未调用 DeepSeek，不评估最终回答质量、长期时间推理或未知问题拒答；也不是独立留出集。
