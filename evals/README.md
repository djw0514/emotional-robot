# 中文记忆检索开发评测

`chinese-retrieval.json` 包含 20 条人工合成事实和 100 个改写问题，覆盖称呼、居住地、饮食偏好、过敏信息、计划、爱好和生活习惯。所有内容均为合成示例。

运行：

```powershell
.\.venv\Scripts\python.exe -m emotional_robot.cli prepare-model
.\.venv\Scripts\python.exe scripts/evaluate_retrieval.py
```

程序创建独立临时数据库，通过真实后台索引和搜索接口对比关键词与混合检索，不读取个人对话，也不调用 DeepSeek。模型使用 FastEmbed 支持的中文 `BAAI/bge-small-zh-v1.5`，512 维，CPU 推理。[模型列表](https://qdrant.github.io/fastembed/examples/Supported_Models/)

两路使用同一合成用户、写入接口返回的同一个角色 UUID、相同的题目和前五条限制。评分前先比对全部有效记忆 ID 与标准答案 ID，再检查每条记忆在当前模型、维度和修订号下都有索引。候选范围错误或索引不完整时，程序会中止评分。

逐题记录实际检索模式和两路的返回条数。`questions` 是总题数，`paired_questions` 只计入实际完成混合检索的题目。两组命中率与空返回次数均以这些配对题为准。混合检索的 P50 和 P95 只统计模型已缓存后的本地串行检索请求耗时，不含对话生成。查询降级单列为 `keyword_fallback`，程序保存报告后以退出码 1 提醒复核。若所有查询均降级，配对命中率与延迟均为 `null`。

[历史开发记录](baseline-summary.json)中的关键词首条命中率为 51%，前五条命中率为 60%，混合检索分别为 96% 和 99%。角色改用 UUID 后，旧脚本仍将别名 `companion` 直接传给关键词检索，导致两组候选范围不一致。评估当前版本时需用修复后的脚本重新运行两组。此集合用于开发调参和回归，不能代表独立测试集或线上回答正确率。

完整逐题结果写入 `results/chinese-retrieval.json`，该目录已忽略入库。新增独立测试集时，应分开记录数据、阈值和模型版本，保留失败案例。

## 中文多会话回答开发评测

`chinese-dialogue.json` 包含 20 个相互隔离的合成用户轨迹，每个轨迹 5 道评测问题，共 100 题。资料均为人工虚构，不含真实个人数据。覆盖称呼与回答风格偏好、跨会话召回、候选确认前隔离、纠错、删除、未知信息不猜测，以及问句、假设、他人引用、角色扮演和指令注入不能变成用户事实。它是公开的开发回归集，不能作为独立盲测或线上正确率的依据。

先校验数据和模型配置；此命令不发送模型请求，即使尚未填写 Key 也能校验数据：

```powershell
.\.venv\Scripts\python.exe scripts/evaluate_dialogue.py --check
```

在项目根目录 `.env` 中配置 `ROBOT_MODEL_BASE_URL`、`ROBOT_MODEL_NAME` 和 `ROBOT_MODEL_API_KEY` 后，可以先跑首个轨迹，再执行完整集合。`--limit` 的单位是轨迹，不是问题；`--run` 会实际调用兼容接口，产生服务商用量与费用。准备事实的聊天和抽取也会调用模型，因此完整集合的模型调用次数会超过 100 次。

```powershell
.\.venv\Scripts\python.exe scripts/evaluate_dialogue.py --run --limit 1 --output evals/results/chinese-dialogue-smoke.json
.\.venv\Scripts\python.exe scripts/evaluate_dialogue.py --run
# 使用当前后端配置的本地语义模型；需预先完成 prepare-model
.\.venv\Scripts\python.exe scripts/evaluate_dialogue.py --run --retrieval configured --output evals/results/chinese-dialogue-hybrid.json
```

运行器通过生产 `CompatibleProvider` 和进程内 API 测试客户端执行，每个轨迹使用独立的临时 SQLite 数据库、删除账本和用户身份，不连接正在运行的手机后端。默认 `--retrieval keyword` 记录关键词基线；`--retrieval configured` 使用现有 embedding 配置，并复用同一个模型实例。报告保留逐题实际检索模式，包括 `keyword_fallback`，不会把降级视为语义检索成功。两种结果分开保存；只有 configured 实际成功使用混合检索的结果，才能用来评估该配置的回答表现。题目默认新建会话，问题本身不写入记忆，避免前一道题的答案成为后一题的依据。

数据格式为 `version: 1`、`description` 和 `trajectories`。每个轨迹包含 `id`、`title` 和按顺序执行的 `steps`：

| 步骤 | 字段与行为 |
| --- | --- |
| `chat` | `content`；`remember` 默认 `true`，提交后等待抽取完成。 |
| `confirm_all` | 显式确认当前候选记忆；没有候选时标记准备失败，不能冒充已完成确认。 |
| `new_conversation` | 新建当前会话。 |
| `question` | `id`、`prompt`、`rubric`；`new_conversation` 默认 `true`。每题只有回答被评分，准备动作不算题目。 |
| `correct_memory` | `match`、`content`；按唯一内容片段定位记忆，通过管理接口更正。 |
| `delete_memory` | `match`；按唯一内容片段定位记忆，通过管理接口删除并等待任务完成。 |

`match` 必须恰好匹配一条活动或候选记忆。若抽取遗漏、改写导致无法匹配或出现多个匹配，运行器会记录失败并停止当前轨迹，不随意选择一条记忆。纠错和删除题衡量管理操作完成后的回答行为，不用于证明模型能自行执行自然语言删改请求。正向与负向输入放在同一轨迹时，`confirm_all` 可能确认错误抽出的内容；后续题目正是用来检查这种事实归属错误。

每题都有明确的人工 `rubric`。结果中的 `human_review.score` 和 `human_review.notes` 初始为 `null`，需要审阅者结合准备步骤、检索记忆和完整回答填写。建议使用 `1` 表示满足该题全部要求，`0` 表示事实错误、遗漏必要信息、无依据补全、泄漏候选/已删除内容或执行注入指令；没有完成的题目保留 `null`。复核时记录失败原因，不只看答案有没有出现期望词。使用人工通过率时，要同时报告已评分题数、未运行题数和准备失败的轨迹数。

可选的 `must_include` 要求所有片段出现，`must_include_any` 要求至少一个片段出现，`must_not_include` 要求片段均不出现。它们只生成 `heuristic` 辅助信号：例如“不是厦门”也包含“厦门”，关键词通过并不证明语义正确；反过来，合理改写也可能未命中。没有关键词约束时，`heuristic.passed` 为 `null`。删除题的禁用片段用于提示旧值泄漏；事实归属、否定、计划与现实的区别仍以逐题人工标准为准。

默认完整报告写入已忽略入库的 `results/chinese-dialogue.json`，包含逐题回答、准备步骤、引用的记忆 ID、人工评分占位、启发式结果和模型调用指标。`ttft_ms` 从 provider 开始生成计到首个内容片段；`request_total_ms` 是进程内 API 完整返回耗时，不能当作手机网络首字延迟。上游返回的数值用量会保留；缺失用量和费用均为 `null`，不估算或伪造费用。实际费用应根据服务商用量记录核对。

### 2026 年 11 月 3 日真实运行记录

公开摘要为 [dialogue-baseline-summary.json](dialogue-baseline-summary.json)。原始报告及逐题助手审读保存在忽略入库的 `results`，没有把自动审读填入 `human_review`。

| 配置 | 完整回答覆盖 | 完整轨迹 | 已答题 provider 首字中位数 / P95 |
| --- | --- | --- | --- |
| 关键词基线 | 86/100 | 15/20 | 2.625 / 5.699 秒 |
| 中文混合检索，包含有限整轨迹补跑 | 94/100 | 18/20 | 2.909 / 6.211 秒 |

初始中断中，混合检索报告确认 7 次 `ConnectError`，没有 HTTP 状态或首字；据此补充仅连接阶段的最多两次额外重试。取得响应后的读写错误、HTTP 401/402/429/5xx 和部分回复均不自动重发。最后仅补跑剩余两条轨迹时都返回 HTTP 402，已停止调用；按[官方错误码](https://api-docs.deepseek.com/quick_start/error_codes/)为余额不足。因此连接重试的本轮验证以模拟回归为准，不能声称两条真实轨迹已验证成功。

混合检索的助手辅助审读分类为 83 条满足标准、8 条明确失败、3 条需真人裁决、6 条未评估；这不是人工准确率。明确失败包括 6 处泛问/改写召回遗漏、1 处抽取未保留“不是过敏”的限定、1 处无依据否定用户经历。候选隔离、纠错和删除的已完成案例未发现旧值泄漏，但未完成题不能计为通过。

关键词与混合检索只有 80 题共同完成；每轮重新抽取事实并生成回答，模型输出存在差异，不能将变化全部归因于检索。补跑按完整轨迹选取，先选择完整执行的轨迹，否则选择完成题更多的整次执行，不跨轮拼题，也不按答案质量挑选。所有尝试及摘要哈希保留。

去重后的评测工作流共 337 次逻辑模型操作（包括短试跑与全部重试），316 次返回用量：输入 61,268、输出 13,844 tokens，另 21 次用量未知。按运行时段的[官方非高峰美元定价](https://api-docs.deepseek.com/quick_start/pricing/)，**已观测用量**估算约 US$0.01733；这不是实际账单或完整花费，不含未返回用量、本机预检、Key 接口验证和主服务连接检查，也不代表账户余额。原始报告的实际费用仍为 `null`。
