# Emotional Robot 架构审查与 GitHub 调研

2026-12-20 · [被审查的提交 90bebbd](https://github.com/djw0514/emotional-robot/tree/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2) · [13 个仓库的 API 快照](github-snapshot-2026-12-20.json) · [上次调研](github-landscape-2026-11-01.md)

**建议保留鸿蒙原生客户端、FastAPI 单体、关系数据库和数据库任务队列。先修聊天恢复和上下文丢失，再把发送、上下文组装、回复提交拆成独立可测的模块。** 现有问题在单用户、单进程、无外部模型的环境里就能触发。增加服务数量无法直接消除这些问题，还会让撤销、删除和失败恢复跨越更多事务边界。

对用户最直观的收益是切后台回来不必猜要不要重发，长聊时早先的约定能继续进入模型，设置过长时可以及时看到原因。三个内置角色初始都在角色扮演模式，按设计隔离现实长期记忆。即使提高现实记忆检索命中率，这三张卡的默认对话也不会因此获得更好的连续性。[角色规则](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/README.md#L19-L29) · [模式分支](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/services/api/src/emotional_robot/app.py#L684-L730)

## 一、当前系统与验证范围

- 新账号默认灵幻新隆，艾拉和鸣濑白羽为可选预置。保留按账号补装预置、保留原选择、已删除的预置不重建等行为。已有会话沿用创建时的模式。[预置注册表](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/services/api/src/emotional_robot/presets/__init__.py) · [初始化](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/services/api/src/emotional_robot/characters.py#L195-L236) · [创建会话](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/services/api/src/emotional_robot/app.py#L269-L298)
- 当前已有按会话和请求编号去重、SSE 流式事件、记忆与上下文版本校验、提示词来源清单、删除日志重放。应保留这些保障，并用跨模块回归测试覆盖失败路径。[模型约束](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/services/api/src/emotional_robot/models.py#L135-L150) · [流式客户端](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/apps/harmony/entry/src/main/ets/services/ApiClient.ets#L88-L192) · [删除日志](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/services/api/src/emotional_robot/ledger.py)
- [公开部署模板](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/infra/compose.public.yaml#L25-L42) 使用 SQLite，[生产模板](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/infra/compose.production.yaml#L45-L66) 使用 PostgreSQL。两者均为单个 API worker，默认关闭嵌入。不能据模板推断实际服务器配置或流量。
- [该提交的 GitHub Actions](https://github.com/djw0514/emotional-robot/actions/runs/50603781571) 中 `backend-and-protocol` 和 `postgres-vector` 均成功。[CI 配置](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/.github/workflows/checks.yml) 包括 Python、Node、冒烟、验收及 PostgreSQL 专项测试。本次增加的是独立诊断，使用内存 SQLite、合成消息、模拟模型与[页面测试桩](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/scripts/test-page-state.mjs)，未访问生产数据，未调用计费模型，未做真机或线上并发压测。

## 二、建议先修的四个问题

### 1. 手机恢复时，可能重发一条已经成功的消息

**复现**　服务端已写入回复，手机还没收到 `completed` 就进入后台。页面调用停止逻辑，原文回填并丢弃 `pendingClientId`。回前台同步后已能看到完整回复，输入框仍有原文。模拟再次点击发送，请求编号从 `request-1` 变成 `request-2`，服务端会把它当作新消息。另一个路径是断网后点历史列表中的当前会话，待重试的原文、编号和入口一起消失。

**改法**　把待发送状态从页面抽到按账号、会话区分的对象里，区分主动停止、系统挂起、网络结果未知和成功。系统挂起时保留原编号及待核对文本，恢复后先用已有 `check_client_id` 对账。成功则只清理该次待发项，不能覆盖用户新编辑的草稿。同一会话重新打开时沿用该状态。注销、切账号和删除会话时清理。现有回执仅能标记最近 200 条里的消息，未找到时不能推断发送失败，长期可增加独立的只读状态查询。

**验收**　模拟服务器提交后丢失完成事件，回前台只显示一条回复且输入框没有旧草稿。断网后重开当前会话仍能核对原编号。重复核对不产生新消息，跨账号不恢复旧文本。

[后台回调](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/apps/harmony/entry/src/main/ets/pages/Index.ets#L85-L94) · [回执读取](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/apps/harmony/entry/src/main/ets/pages/Index.ets#L487-L507) · [重开会话](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/apps/harmony/entry/src/main/ets/pages/Index.ets#L535-L561) · [取消与发送](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/apps/harmony/entry/src/main/ets/pages/Index.ets#L595-L684) · [后端回执](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/services/api/src/emotional_robot/app.py#L427-L467) · [去重逻辑](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/services/api/src/emotional_robot/app.py#L644-L689)

### 2. 中文摘要已经生成，模型请求里却没有它

摘要生成按 1,600 个字符挑选完整消息。组装请求按 UTF-8 字节估算，摘要上限 1,800，还要计入序列化、标签和说明。超限就丢弃整段。默认总输入预算为 `8192 − 1500 − 256 = 6436` 个估算单位。下列数值均为项目内部估算，不能当作供应商分词或计费量。

**对照一**　构造 41 条用户和助手交替消息，从用户开始，每条 25 个“你”。取最后 20 条作为近期窗口，早先 21 条生成的摘录为 627 字符、1,839 字节，未加包装就已超限。使用原卡、常驻世界书、显示名“测试”、无额外状态和场景，保持相同的 18 条历史及当前消息。仅在测试输入中把摘录缩短到能完整容纳的问答对，同步裁剪来源编号。

| 初始角色 | 原请求输入估算 | 原摘录进入请求的消息数 | 实验中能放入的完整旧问答 | 新输入估算 |
| --- | ---: | ---: | ---: | ---: |
| 灵幻新隆 | 5,956 | 0 | 1 对 | 6,282 |
| 艾拉 | 6,040 | 0 | 1 对 | 6,366 |
| 鸣濑白羽 | 5,434 | 0 | 4 对 | 6,276 |

**对照二**　另走实际 API，在各自开场白后插入 40 条合成消息，再发 25 个汉字。三个会话均完成，保存的 `prompt_manifest` 均记录 `summary / budget_exceeded`。新会话直接发 1,500 个“你”，三张原卡都返回 HTTP 422，输入框和接口却允许 8,000 字符。单独传入 400 个汉字的会话场景也会超过 1,000 的分段上限，界面允许 4,000 字符。能保存场景并不能保证它会进入本轮请求。

**改法**　让摘要和提示组装共用最终序列化计量。优先保留固定规则、身份和最新消息，按剩余空间选取完整问答和对应来源，不截断否定词或限定条件。对场景和输入显示动态约束，明确被省略的原因。用已有清单统计按模式和预置区分的摘要采纳率、场景丢弃率和 422 次数，只记录计数。准确分词可作为后续适配项，先保留保守回退。

**验收**　上面的 41 条样例至少保留一对旧问答，原有近期历史不减少，输入始终在限额内。补充世界书多条命中、长场景、混合中英文、表情符号、过期来源和删除后不可再引用的用例。

[摘要生成](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/services/api/src/emotional_robot/summaries.py#L10-L58) · [预算估算](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/services/api/src/emotional_robot/prompt_builder.py#L30-L102) · [可选段落](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/services/api/src/emotional_robot/prompt_builder.py#L183-L275) · [API 组装与 422](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/services/api/src/emotional_robot/app.py#L783-L804) · [请求模型](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/services/api/src/emotional_robot/schemas.py#L16-L24) · [场景](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/apps/harmony/entry/src/main/ets/pages/Index.ets#L1005-L1012) · [输入框](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/apps/harmony/entry/src/main/ets/pages/Index.ets#L1120-L1127)

### 3. 已中断的旧流仍能输出，同一角色的状态还可能回退

| 场景 | 本地验证 | 建议和验收标准 |
| --- | --- | --- |
| 同会话旧流仍在等模型 | 把运行记录的创建时间回拨 181 秒，再发一条消息。第二条已完成，第一条库中为 `interrupted`，但旧连接仍收到 10 个模拟分片，直到末尾才报错。此为模拟超时路径，未测实际触发频率。 | 以活动租约或明确总时限回收任务。在每个分片前同步检查运行状态和两项版本，已中断的流在下一次检查后停止发送，不能再提交回复。成功重放须按 `completed` 校验。 |
| 同角色两个会话反序完成 | A 发 `hello` 等待，B 发“开心”先完成，A 随后完成。两次都成功，状态修订号变为 2，但表示语气倾向的 `valence` 从 0.45 退回旧快照的 0，内部时间也倒退。 | 明确以成功提交顺序更新语气。在提交锁内读取最新状态再应用本轮变化，另测取消、重放和清空状态。若以后采用会话独立状态，需要先确定产品语义。 |
| 流式数据库开销 | 从模拟上游恢复到正常关闭，10 个分片在事件循环线程触发 30 条 SQL。其中逐片校验占 20 条查询，成功提交和最终清理各执行一次用户写锁。第二次未插入重复回复。 | 单次查询读取运行状态和两项版本。把完整的短事务移到工作线程并在该线程创建和关闭 Session，保留每片撤销校验。成功后跳过重复写锁，断线仍要兜底收尾。 |

[运行回收](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/services/api/src/emotional_robot/app.py#L662-L677) · [状态快照](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/services/api/src/emotional_robot/app.py#L781-L783) · [流式检查与写入](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/services/api/src/emotional_robot/app.py#L806-L912) · [最终清理](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/services/api/src/emotional_robot/app.py#L71-L82) · [状态计算](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/services/api/src/emotional_robot/state_engine.py#L49-L61)

### 4. 修正评测的角色范围，才能比较检索方案

[检索脚本](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/scripts/evaluate_retrieval.py#L44-L71) 通过 API 写入记忆，服务端将旧别名 `companion` 解析成角色 UUID。关键词分支直接把别名交给底层 `recall`，混合分支通过 API 解析后查询。底层使用严格的角色 ID 过滤。**应修评测调用方，保留线上隔离规则。** [别名解析](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/services/api/src/emotional_robot/characters.py#L238-L260) · [写入与查询](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/services/api/src/emotional_robot/app.py#L469-L515) · [范围过滤](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/services/api/src/emotional_robot/memory.py#L65-L79)

在同一个内存库写入[开发集](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/evals/chinese-retrieval.json)的 20 条事实，对同一批 100 问调用现有关键词函数，仅替换角色参数。

| 查询范围 | 零返回 | 首条命中 | 前五条命中 |
| --- | ---: | ---: | ---: |
| 旧别名直接传入 | 100 | 0 | 0 |
| 写入时的角色 UUID | 30 | 52 | 61 |

[历史结果](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/evals/baseline-summary.json)记录的关键词前五命中 60/100、混合 99/100 属于之前的开发评测。本次没有运行嵌入模型，不能把 61 和历史 99 直接比较。建议让两组共享同一角色、数据快照、问题和限制数，预检候选数量与标准答案 ID，单独报告降级和空返回，加入一条固定事实的 CI 校验。

[对话评测](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/scripts/evaluate_dialogue.py#L273-L275)用空请求建会话，默认走[旧陪伴角色](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/services/api/src/emotional_robot/schemas.py#L10-L13)。下一轮分开评价两种模式，保留独立盲测集。

- **现实陪伴**　分别测事实检索命中、实际进入请求的比例、回答正确率、纠错后旧值复现率、资料不足时能否明确表示未知。比较同题成功回答，并单列超时、模型失败和首字耗时。
- **角色扮演**　逐卡验证身份及语气、世界书关键词、长聊约定、场景切换和跨角色隔离。例如白羽的“西瓜冰棒”测试要检查命中条目、最终入模和回答表现，三者分开计数。现实记忆读写、已删内容复现及跨账号串用必须为零。

## 三、规模与其他问题

### 缓存了摘录仍需加载全部历史

[聊天准备](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/services/api/src/emotional_robot/app.py#L738-L795)在用户写锁内先取近期 200 条，之后 [refresh_summary](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/services/api/src/emotional_robot/summaries.py#L101-L185) 又查询全部有效消息，逐条构造字典并检查来源。已有相同摘要也要等到这些工作完成后才能复用。

本机 SQLite 内存库，每条消息 25 个汉字，用户和助手交替。每个规模预热一次，之后每次用新 Session 读取不变的会话，重复 7 次。用 SQLAlchemy 的 Message 加载事件计数，只计摘要函数耗时，排除建库、填充、模型和网络。

| 有效消息数 | 每次加载的消息对象 | 耗时中位数 |
| ---: | ---: | ---: |
| 100 | 100 | 15.62 ms |
| 1,000 | 1,000 | 87.34 ms |
| 10,000 | 10,000 | 707.04 ms |

优先控制每轮读取的行数。保存摘录对应的历史边界和来源编号，窗口前移时只处理移出的完整问答。版本变化或来源删除时使旧摘录失效，限制回查范围并重建。排序统一使用创建时间和 ID。验收时用同样的三个规模验证未变化会话不再全量加载，并单独测 PostgreSQL 下的锁等待和首字延迟。以上数据仅说明本机函数开销。

### 其他已验证的行为

| 问题 | 建议 |
| --- | --- |
| [记忆队列](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/services/api/src/emotional_robot/worker.py#L57-L71)中，先入队再暂停新记忆，仍触发一次模拟抽取。[写入前](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/services/api/src/emotional_robot/memory.py#L350-L354)才复核开关，仍关闭时不会写入新事实。 | 优先明确暂停时如何处理排队任务，外部调用前复核用户开关和来源可用性，保存前继续复核。测试暂停、重开及任务重试。 |
| [切换角色](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/apps/harmony/entry/src/main/ets/pages/Index.ets#L251-L281)依赖记忆接口成功。[发送后](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/apps/harmony/entry/src/main/ets/pages/Index.ets#L583-L593)又串行刷新消息和记忆。模拟记忆接口失败可以阻断切换。 | 角色、会话和消息一起切换，记忆另行加载并局部重试。切换前清空旧角色的记忆展示，继续按账号、角色及请求代次拒绝过期响应。 |
| [记忆列表](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/apps/harmony/entry/src/main/ets/pages/Index.ets#L510-L513)只取前 200 条再本地筛选。唯一待确认项在第 201 条时会误报空列表。 | 直接使用已有的 [status 和 offset](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/services/api/src/emotional_robot/app.py#L484-L515)。会话和消息再增加可选游标，保留无参请求的现有响应。 |
| [角色导入](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/apps/harmony/entry/src/main/ets/components/CompanionManager.ets#L282-L298)成功后若刷新资料失败，表单仍可提交，第二次会[创建另一份角色及世界书](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/services/api/src/emotional_robot/character_routes.py#L126-L138)。 | 收到 201 先接纳新角色 ID、结束提交，再刷新资料。读取失败只重试读取。 |
| [任务领取](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/services/api/src/emotional_robot/worker.py#L21-L47)默认每半秒轮询。当前迁移下 SQLite 空闲查询计划中，过期回收和领取均扫描任务表，领取还要临时排序。 | 分离回收频率和空闲退避。在有代表性的任务分布上检查执行计划，再选择状态与可用时间、租约到期时间的组合索引。保留删除任务优先级。 |

**删除影响需要单独决策。** [现有策略](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/README.md#L130)为防止已删信息再次出现，单删一条消息或一条记忆也会清理整个账号跨角色的助手回复，界面已有警告。建议先预览影响会话数和回复数。若要缩小范围，必须先记全消息、记忆、摘要和后续回复间的传递依赖，并验证恢复备份后的删除重放。缺失来源的旧数据保留保守清理，不能只按直接引用的记忆 ID 删除。[消息删除](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/services/api/src/emotional_robot/message_deletion.py#L110-L139) · [遗忘](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/services/api/src/emotional_robot/memory.py#L307-L329) · [重放](https://github.com/djw0514/emotional-robot/blob/90bebbded200fa03a8ff815cdcdc0d4bb35a10c2/services/api/src/emotional_robot/ledger.py#L83-L146)

## 四、GitHub 项目预研

按与手机聊天、角色扮演、记忆管理和后续扩展的关联度选择样本。其中 12 个项目超过 9,000 星，另选 LongMemEval 作为专项评测参考。星标和默认分支最近一次提交来自 2026-12-20 的 [GitHub REST 快照](github-snapshot-2026-12-20.json)，日期按 2026 年 UTC 月日显示，点击日期查看固定提交。采样时均未标为归档。星标表示关注度，提交时间也可能对应文档或依赖更新。调研核对了官方资料和部分源码，未进行同环境的跨项目性能比赛。

| 项目 | 星标 | 最近提交 | 对应问题 | 可借鉴的做法与适用边界 |
| --- | ---: | --- | --- | --- |
| [RikkaHub](https://github.com/rikkahub/rikkahub) | 9,665 | [12-20](https://github.com/rikkahub/rikkahub/commit/7a8a551646fec43abac70185461a90ae42afd40a) | 手机聊天 | [ChatService](https://github.com/rikkahub/rikkahub/blob/7a8a551646fec43abac70185461a90ae42afd40a/app/src/main/java/me/rerere/rikkahub/service/ChatService.kt#L262-L282) 按会话暴露生成任务、回复 ID 与处理状态。把请求状态从鸿蒙页面移出，生命周期由会话拥有。无需移植安卓后台服务。 |
| [SillyTavern](https://github.com/SillyTavern/SillyTavern) | 36,947 | [12-18](https://github.com/SillyTavern/SillyTavern/commit/72aa6b3e6c7c9c503829b7975a3e62d5c1507d70) | 角色与世界书 | [World Info](https://docs.sillytavern.app/usage/core-concepts/worldinfo/) 支持相对预算与绝对上限，[Prompt Manager](https://docs.sillytavern.app/usage/prompts/prompt-manager/) 管理提示段落。优先让用户看清条目被触发后是否真的进入本轮，不必全量复制编辑器。 |
| [AstrBot](https://github.com/AstrBotDevs/AstrBot) | 48,616 | [12-20](https://github.com/AstrBotDevs/AstrBot/commit/938f9c0352245c0a090020d7e175b40dadcf15c5) | 会话历史 | [WebUI](https://docs.astrbot.app/use/webui.html) 首次只读近期会话，接近底部补页，失败可局部重试。适合处理本项目的历史上限和独立加载。 |
| [Open WebUI](https://github.com/open-webui/open-webui) | 161,561 | [12-19](https://github.com/open-webui/open-webui/commit/8f8ff29b4c6e869049ccc915b2d73ab5ff3f03d4) | 请求流程 | [Functions](https://docs.openwebui.com/features/functions/) 区分模型调用前、流式分片及回复后处理。只借用阶段边界，鉴权和删除检查始终由应用掌握。 |
| [Mem0](https://github.com/mem0ai/mem0) | 70,742 | [12-16](https://github.com/mem0ai/mem0/commit/01e71093f862b7a76d83384433f7be3a955da06e) | 记忆范围 | [检索说明](https://github.com/mem0ai/mem0/blob/main/docs/core-concepts/how-it-works.mdx) 将用户、智能体和运行范围作为过滤条件。创建、检索、评测共用角色 ID 解析，保留本项目的用户确认。 |
| [Hindsight](https://github.com/hindsightai/hindsight) | 75,200 | [12-19](https://github.com/hindsightai/hindsight/commit/8fab6bae82c5f10056434c5b014df2dbd7fc7b5c) | 记忆职责 | [Retain、Recall、Reflect](https://github.com/hindsightai/hindsight#readme) 区分保存、召回和综合。把“查到了”“放进请求了”“答对了”分开评测。暂不追加一次模型调用。 |
| [Graphiti](https://github.com/getzep/graphiti) | 33,691 | [12-19](https://github.com/getzep/graphiti/commit/4c32cfe993c1d9ef8f07ffa283b00cb65cec7985) | 事实变更 | [时间范围与证据来源](https://github.com/getzep/graphiti#readme) 区分当前和曾经成立的事实。先验证已纠正偏好不会复现，遇到明确的跨事件关系问题再评估图数据库。 |
| [OpenViking](https://github.com/volcengine/OpenViking) | 43,879 | [12-19](https://github.com/volcengine/OpenViking/commit/4a94e6f37ec219e4128255c1f3304c2474f19047) | 分层上下文 | [L0、L1、L2](https://github.com/volcengine/OpenViking#readme) 通过不同粒度的摘要与原文控制读取。借鉴按需读取和追溯来源，保留轻量会话摘录。 |
| [pgvector](https://github.com/pgvector/pgvector) | 24,068 | [12-20](https://github.com/pgvector/pgvector/commit/b41c7f8fb9498f80f468526dbc0d5f102d62fba7) | 向量查询 | [过滤与索引](https://github.com/pgvector/pgvector#filtering) 说明共享近似索引与过滤会影响召回。按用户和角色过滤后的精确检索先做基线，再判断是否需要近似索引。 |
| [LongMemEval](https://github.com/xiaowu0162/LongMemEval) | 1,285 | [05-11](https://github.com/xiaowu0162/LongMemEval/commit/9e0b455f4ef0e2ab8f2e582289761153549043fc) | 评测基准 | [任务分类](https://github.com/xiaowu0162/LongMemEval#readme) 涵盖知识更新、时间推理与证据不足时拒答。优先改造成中文、跨角色、可撤销的独立题组。 |
| [AIRI](https://github.com/moeru-ai/airi) | 52,484 | [12-19](https://github.com/moeru-ai/airi/commit/e8da2a1e638e19b4bbf267f622f02fbe8eb3aebc) | 端与角色 | [架构图](https://github.com/moeru-ai/airi#readme) 将角色领域、音频管线和渲染器拆开。当前只保留独立的角色表达状态，未来做语音或形象时再接渲染层。 |
| [Open-LLM-VTuber](https://github.com/Open-LLM-VTuber/Open-LLM-VTuber) | 15,354 | [05-15](https://github.com/Open-LLM-VTuber/Open-LLM-VTuber/commit/992309c0aa19845960228f880013d4685fde93b5) | 语音交互 | [模块与打断](https://github.com/Open-LLM-VTuber/Open-LLM-VTuber#readme) 为识别、合成和用户打断提供参考。有语音需求时把播放取消与文本提交分开。 |
| [Pipecat](https://github.com/pipecat-ai/pipecat) | 17,947 | [12-19](https://github.com/pipecat-ai/pipecat/commit/a5dc0dd4782b5df7a6750de03d47fa6d44b2a832) | 实时语音 | [可组合的处理管线](https://github.com/pipecat-ai/pipecat#readme) 适合持续音频流。现有文字聊天继续用 SSE，双向实时媒体需求确定后再验证。 |

## 五、建议的模块边界与交付顺序

```mermaid
flowchart TD
    P["鸿蒙页面"] --> T["会话发送与回执核对"]
    P --> M["记忆列表与局部重试"]
    T --> A["现有 HTTP 与 SSE 协议"]
    M --> A
    subgraph API["单个 FastAPI 应用"]
      A --> B["准备本轮 · 鉴权、去重、短事务"]
      B --> C["组装上下文 · 角色、世界书、摘要、预算与来源"]
      C --> D["调用模型 · 输出前核对运行状态和版本"]
      D --> E["完成本轮 · 重新校验、提交回复和角色状态"]
      A --> F["记忆管理与遗忘"]
    end
    B --> DB[("关系库与任务表")]
    E --> DB
    F --> DB
    F --> L[("独立删除日志")]
    DB <--> W["现有后台任务 · 抽取、索引、清理"]
```

图中只画主要数据流。准备和提交分别使用短事务，调用模型时不持有写锁。上下文组装尽量处理不可变数据，保留发送前、流式过程中和完成时的有效性检查。先把现有逻辑抽成函数或类，每个步骤均能独立回退，暂不新增网络服务。

| 顺序 | 建议独立交付的变更 | 是否涉及手机更新 | 通过条件 |
| --- | --- | --- | --- |
| 1 | 修评测角色 ID，加入三个内置卡和失败路径的回归样例 | 无需 | 关键词与混合检索共享同一范围。能稳定复现摘要丢失、断线和并发问题。 |
| 2 | 修正流式终止与状态提交，抽取前复核开关。统一摘要预算，控制历史读取量 | 后端可单独部署，保持原协议 | 旧流不再继续输出，已完成请求只提交一次，跨会话状态不回退，删除与恢复回归通过。 |
| 3 | 提取客户端会话状态，恢复前核对回执，记忆分页与独立加载，导入只提交一次 | 需要新版 HAP | 旧接口仍可用。真机完成切后台、断网、重开会话、快速切角色、切账号和旧草稿验证。 |
| 4 | 补齐监测，评估查询索引、数据库和 worker 部署 | 纯服务端改动无需 | 对比同负载下的首字耗时、锁等待、排队时间、每分片查询数、答案质量和删除回归。 |

**何时进一步升级**

- **PostgreSQL**　若实际在用 SQLite，先量写锁等待和并发请求。修完长事务后仍因写入串行影响体验，或需要多实例时，再演练现有 PostgreSQL 模板、备份恢复和删除日志重放。迁库与启用向量检索分别决策。
- **独立 worker**　先确认索引、退避和任务处理耗时。若抽取积压持续增长，或本地嵌入争用聊天所需资源，再把现有消费者移出 API 进程。移出时关闭原进程的自动消费者，验证租约、幂等与用户密钥读取。暂不增加 Redis 或独立消息中间件。
- **记忆框架或图数据库**　仅当统一评测后仍有明确的时间关系、多跳查询或冲突消解缺口，再做旁路实验。候选方案必须能按用户与角色隔离、保留证据、纠错、彻底删除并支持备份重放。角色扮演若需要跨会话剧情记忆，应单独设计可清空的虚构记录，并与现实事实隔离。
- **语音和动画**　先稳定文字请求的挂起、取消与恢复。语音功能立项后再决定双向传输、打断和渲染方式。

本文记录审查时的代码和测试结果，源码链接固定到审查提交。后续实施与验证见[优化日程](../implementation-plan.md#后续优化日程)。
