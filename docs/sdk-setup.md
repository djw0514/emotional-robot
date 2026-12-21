# 鸿蒙开发环境与构建记录

本文保留工程验证结论，工具路径、设备标识、局域网地址和域名已脱敏为占位示例；复现时使用自己的配置。

## 三四阶段真机验收清单

2026 年 12 月 21 日，以下检查待执行。本轮环境未登记完整的 DevEco API 26 工具链。下文历史签名包不包含这次的界面。准备好工具链后，在仓库根目录依次运行 `.\scripts\harmony.ps1 doctor`、`.\scripts\harmony.ps1 check` 和 `.\scripts\harmony.ps1 build`，核对包名、签名、版本和生成时间。使用隔离的 v9 测试服务和两个测试账号，不在日常聊天账号中演练删除。

| 检查 | 操作及通过条件 |
| --- | --- |
| 页面切换 | 在慢速网络下连续切换聊天、角色、记忆和设置。点角色后应立即看到目标角色与返回按钮。返回、改选或切到其他页面，原请求完成后不得跳回或覆盖新草稿。历史列表刷新中仍能返回或打开已有会话。 |
| 记忆与剧情开关 | 连续点击记忆开关，最后一次选择应与重新登录后看到的状态一致。保存中可换页，发送与重试应等保存结束。模拟网络失败，核对回滚和提示。开启或确认暂停剧情后应立即给出进度提示。 |
| 联网和无痕 | 用[共享例句](../packages/contracts/search-intents.json)验证实时预览和「仅聊天」。确认取消后无检索请求，正常搜索显示来源，打开链接前须确认。检查小屏键盘、切换会话、无痕退后台和旧客户端来源链接。 |
| 回执和草稿 | 发送后编辑下一条草稿，切到后台，在服务端完成后模拟丢失最后一个流事件。回前台、重开会话并切换角色，已完成回复只出现一次，新草稿保留。断开连接换账号，旧草稿和重试入口均不可见。 |
| 长列表和局部故障 | 在同一角色准备超过 100 个会话、单会话超过 200 条消息，向前翻页核对边界无重复。第 201 条记忆设为待确认，筛选后可见。让记忆读取失败，仍可聊天。模拟导入成功但列表刷新失败，重试后只增加一个角色。 |
| 输入和删除预览 | 竖屏、横屏及键盘弹出时检查长中文、表情和多行场景，核对预算与未采用说明。对照两个角色的会话数和回复数，取消删除后重新打开记录，内容应保留。 |
| 角色隔离 | 用白羽保存一条虚构约定，换新会话追问，再切到灵幻、艾拉、现实陪伴和另一个账号，只有原角色的扮演会话能使用。纠错、到期和删除后用新会话追问，不应提及旧约定。检查失败重发、暂停、重置和重复回执对进度的影响。 |

## 过往构建记录

2026 年 11 月 2 日已接入用户提供的 `<deveco-root>`，并使用其中的 API 26 SDK 编译成功。随后使用用户在 IDE 中生成的调试签名，在已连接的 API 26 手机上安装和启动成功。该目录已经包含目标 SDK，无需重新下载安装。

| 工具 | 已验证版本 | 实际来源 |
| --- | --- | --- |
| DevEco Studio | 26.0.0.865 | `<deveco-root>` |
| HarmonyOS SDK | API 26 / 26.0.0.105 / Release | Studio 的 `sdk/default` |
| Hvigor 与 HarmonyOS 插件 | 6.26.9 | Studio 的 `tools/hvigor` |
| Node.js | 24.14.1 | Studio 的 `tools/node` |
| JetBrains Runtime JDK | 25.0.2 | Studio 的 `jbr` |
| 华为 DevEco CLI | 1.3.10 | `data/private/toolchains/deveco-cli` |

SDK 版本依据安装包内 `sdk/default/openharmony/ets/oh-uni-package.json` 及工具链元数据核对。工程的 compile、compatible、target SDK 版本与 Hvigor 模型版本使用 `26.0.0`，不填写系统名称 `7.0.0`。

本轮角色新版的构建、安装状态见文末“角色管理新版”。本文件此前的真机安装、公网和模型验收记录均属于各自当时的版本，不能替代新功能验收。

构建脚本优先使用已登记 Studio 自带的 Node 与 JDK。此前下载并核对过官方 SHA-256 的 Node 24.14.1、Temurin JDK 21.0.13+9 仍保留在项目私有目录，作为工具链未提供运行时时的备选；未改动系统全局 Node 或 Java。

## 在当前电脑复现

在仓库根目录执行：

```powershell
powershell -ExecutionPolicy Bypass -File scripts/harmony.ps1 doctor -ToolchainRoot '<deveco-root>'
powershell -ExecutionPolicy Bypass -File scripts/harmony.ps1 check
powershell -ExecutionPolicy Bypass -File scripts/harmony.ps1 build
```

`doctor` 验证运行时和 CLI，并将工具链路径保存到忽略入库的 `data/private/toolchains/sdk-install.json`。后续调用无需重复指定 `-ToolchainRoot`。构建时只在子进程中配置环境变量，不写系统环境；Hvigor 与 ohpm 会正常写入用户缓存。

新克隆仓库时，还需安装 CLI 并创建本机构建配置：

```powershell
& '<deveco-root>\tools\node\npm.cmd' install --prefix data/private/toolchains/deveco-cli --no-audit --no-fund @deveco/deveco-cli@1.3.10
if (-not (Test-Path apps/harmony/build-profile.json5)) {
    Copy-Item apps/harmony/build-profile.json5.example apps/harmony/build-profile.json5
}
```

实际 `build-profile.json5`、本机路径、证书、下载包、缓存和构建产物均已忽略入库。现有配置可能包含自己的签名信息，保留该文件，不直接覆盖。

## 已验证结果

- `doctor`：退出码 0，使用 Studio 自带 Node 24.14.1 和 JBR 25.0.2，识别 API 26。
- `check`：5 个 ArkTS 文件，0 错误、6 条提示。
- `build`：`BUILD SUCCESSFUL`，签名关联修复后生成 `entry-default-signed.hap`。
- SSE 回归：4 项通过，涵盖中文 UTF-8 分包、CRLF、多行事件、不完整和超长帧。
- HAP 校验：ZIP 完整性通过，包含模块清单、`ets/modules.abc`、资源及 SDK 信息。
- 真机安装：`hdc install` 返回 `install bundle successfully`。
- 真机启动：手机解锁后 `aa start -a EntryAbility -b com.djw0514.emotionalrobot` 返回 `start ability successfully`。

用于手机安装的产物：`apps/harmony/entry/build/default/outputs/default/entry-default-signed.hap`。

同目录还会生成 `entry-default-unsigned.hap`，该包不能直接安装到手机。调试签名包、证书与签名配置只保存在本机，不提交 GitHub。

检查器对网络请求报告权限提示，已核对清单及 HAP 中存在 `ohos.permission.INTERNET`；另有 4 处平台 API 异常处理提示。网络调用由上层页面捕获错误，Preferences 初始化调用带有失败回调。构建器另对模块包版本 `0.1.0` 给出警告：其当前校验规则要求主版本从 1 开始；保留原型版本，未影响 HAP 生成。

## 自动签名与构建关联

手机安装时报 `9568320 / no signature file` 时，先看正在安装的文件名。本次失败的包是 `entry-default-unsigned.hap`；本机证书文件已生成，但 `app.products` 中的 `default` 未选择签名配置。

新电脑按以下顺序配置：

1. 手机开启开发者模式和 USB 调试，连接电脑并同意调试授权，确认 `hdc list targets` 能列出设备。
2. 在 DevEco Studio 打开 `apps/harmony`，进入 File > Project Structure > Signing Configs，使用自己的开发者账号自动生成 `default` 调试签名。
3. 到 Project/Product 选择 `default`，将 Signing Config 设为已生成的 `default`，点击 Apply / OK。对应本机 `build-profile.json5` 中 `app.products` 的 `default` 对象需要有 `"signingConfig": "default"`；保留 IDE 已生成的 `app.signingConfigs` 及其中的证书配置。
4. 同步项目并重新构建，确认输出中出现 `entry-default-signed.hap`。
5. 在 IDE 选择手机运行应用。手机需保持解锁亮屏；锁屏时启动可能报 `10106102`，解锁后重试即可。

本次已完成上述步骤，安装与启动均成功。后续只需沿用本机配置；新克隆的仓库不包含个人证书，仍需自行生成并关联签名。

## 下一步：手机业务联调

2026 年 11 月 3 日已重新完成 API 26 检查和签名构建，并通过 `hdc install -r` 更新手机上的应用。HAP 的 ZIP 校验通过；本轮启动因设备锁屏返回 10106102，未执行手机界面业务。后端已在 `0.0.0.0:8000` 重启，局域网健康及连接口令验证通过，仍为演示模式。

解锁并保持亮屏后按顺序验收：

1. 在设置页填写受信任的 HTTPS 地址或 USB 转发的回环地址和应用连接口令，点击连接。错误口令应提示错误，重复点击不能产生并发连接。
2. 发送“请叫我小周”，检查中文增量显示；稍后到记忆页刷新，核对来源原文。新建对话后问“我叫什么”，应召回称呼。
3. 将称呼纠正为“小林”，核对版本记录及新会话召回。再发送“请叫我小李”，核对冲突候选的确认操作。
4. 忘记测试记忆，等待在线清理，核对列表、相关来源及后续对话。该操作也会清理同源记忆和已有助手回复；使用专门的测试账号或测试数据。
5. 回复生成期间点击停止，检查半截回复不作为已保存消息，原文回到输入框且可以继续聊天。演示回复很快，此项适合在真实模型下复验。
6. 回复期间切后台，再返回前台，检查页面不再卡在“停止”，历史记录会同步。断网再发送应明确失败，恢复网络后可重试或刷新；已完成请求的重试不能新增重复消息。
7. 切换到 `compatible` 并重启后端，使用独立测试账号在设置页配置个人 Key，重复上述流程，测量回答质量和延迟。真实模型和搜索请求会计费。

独立后端流程可先运行 `.\.venv\Scripts\python.exe scripts/acceptance.py`；10 项真实 HTTP 检查已通过，使用临时数据库和随机端口，不操作手机或真实模型。本轮完整回归记录为 Python 45 项通过、PostgreSQL 1 项跳过、客户端 20 项通过；ArkTS 为 0 错误、2 条已核对的网络权限提示。

## 本轮手机实测结果

用户解锁后，应用启动成功，通过以下 7 项界面及服务端数据交叉检查：局域网连接与鉴权（也检查了错误口令提示）、中文聊天完成、自动记忆及来源展示、新会话召回、记忆纠错和版本记录、纠错后的召回、冲突候选确认。测试使用独立用户，纠错和删除均针对测试内容。

手机删除请求报连接中断，后端数据仍保留。定位本机 SDK `@ohos.net.http.d.ts` 的说明：无额外数据时不能传空字符串 `extraData`；已改为 `undefined`，并补充 GET/DELETE/JSON 修改请求的回归。另补记忆详情刷新与迟到响应保护。本轮客户端测试增加到 25 项，ArkTS 为 0 错误、2 条已核对权限提示；签名构建和 `hdc install -r` 更新成功。

更新后设备再次锁屏，随后 USB 调试设备列表为 `[Empty]`。以下尚未完成，不记为通过：删除修复后的手机复验、慢速回复中停止、切后台及返回同步、服务不可用后的重试。临时 8011 慢速后端用于这些场景的准备，结束本轮时关闭；8000 开发后端继续运行。真实 DeepSeek 调用仍待本机 Key。

## 继续验收结果：剩余场景已通过

再次继续后，Windows 即插即用列表能识别 HDC USB 设备。执行 `hdc start -r` 后调试状态由 Unauthorized 恢复为 Connected，应用正常启动。此前的 `[Empty]` 不能单独证明数据线已拔出；本轮通过重建调试连接恢复了设备访问。

本轮电脑地址仍为 `<host-lan-ip>`，手机为 `<phone-lan-ip>/16`，手机直连 8000 超时。电脑自身的回环和局域网健康检查均通过，Windows 后端监听 `0.0.0.0:8000`，Public 配置已有匹配 Python 路径的入站允许规则，未修改防火墙。当前证据不足以确定网络阻断原因。

用 USB 反向转发完成剩余手机场景：

| 场景 | 实际结果 |
| --- | --- |
| 删除修复复验 | 手机上确认忘记后显示清理完成，详情清空；服务端详情返回 404 |
| 删除后召回 | 手机新建会话询问称呼，不再出现已删除的测试称呼 |
| 停止回复 | 隔离慢速演示流生成中点击停止，原文恢复输入框，历史只保留用户消息 |
| 后台与前台切换 | 生成中按 Home，再启动应用，停止状态解除且同步历史，无半截助手消息 |
| 服务不可用后重试 | 关闭隔离测试后端，手机发送失败显示重试；重启后点击重试成功，仅保存一条用户消息和一条助手回复 |

累计 13 项手机检查通过（含隔离慢速后端连接），机器记录为 `data/private/phone-acceptance-report.json`。故障恢复测试模拟的是服务不可用，尚未验证实际 Wi-Fi/蜂窝切换、来电或真实 DeepSeek 输出与耗时。

测试结束后已关闭临时 8011 后端、移除其 USB 转发，并用 `power-shell timeout -r` 恢复临时调整的息屏时间。手机已切回正常演示账号，当前服务地址为 `http://127.0.0.1:8000`，依赖仍保留的 USB 转发：

```powershell
& '<deveco-root>\sdk\default\openharmony\toolchains\hdc.exe' -t '<device-id>' rport tcp:8000 tcp:8000
```

保持数据线及调试连接才能使用该回环地址；脱离 USB 前需恢复可访问的局域网或 HTTPS 服务地址。

### 真实模型与个人 Key 更新

2026 年 11 月 3 日随后已验证 DeepSeek 流式回复和记忆抽取，并通过真实 HTTP 调用验证个人 Key 保存及聊天完成。主服务已切换 `compatible`、关闭演示账号；为项目主人创建了独立连接口令并将本机 Key 加密绑定到该账号，凭据保存在忽略入库的 `data/private/owner-account.json`，正文不写入文档。数据库已迁移到 `0004_model_key_versions`，升级前快照保存在 `data/private/backups`。

客户端设置页新增个人 Key 的验证保存、更换、移除和断开换账号。密钥输入不写入 Preferences；配置请求要求 HTTPS 或 USB 回环连接。36 项客户端回归、ArkTS 检查（5 个文件、0 错误）和签名构建通过，最新包位于 `apps/harmony/entry/build/default/outputs/default/entry-default-signed.hap`。本轮 HDC 从 Offline 变为没有 USB 目标，尚未安装新包或复验该页面；不能沿用此前 13 项演示验收来宣称真实 Key 页面已通过。

Windows 只读检查确认主机 `<host-lan-ip>:8000` 监听及本机访问正常、匹配的 Python Public TCP 入站允许规则存在；手机尚未恢复连接，无法复查其当前地址或 TCP。可运行 `scripts/diagnose-lan.ps1 -DeviceId '<device-id>'` 复现诊断；未更改防火墙规则，局域网根因仍待手机端证据。

收尾状态：个人 Key 验证与聊天均加入明确的余额不足提示，最终 HAP 已重新签名生成，但未安装。真实模型评测补跑收到 DeepSeek 402，已停止新增模型调用；后端进程仍运行，健康检查通过不代表上游余额可用。继续真实手机验收前，需要恢复 USB 调试连接，并由用户核对模型账户余额或改用可用 Key。

### 最新签名包安装与设置页复验

用户重新允许 USB 调试并解锁后，设备 `<device-id>` 恢复 Connected。最新 231,619 字节签名包通过 `hdc install -r` 更新安装（`install bundle successfully`），`aa start` 返回 `start ability successfully`；包名和入口保持 `com.djw0514.emotionalrobot` / `EntryAbility`。安装包 SHA-256 为 `c277405565bb0656a17b48305d9f718a68280754ed21bf22d84b8073d4a155a1`。

本机后端已恢复启动，健康检查为 `compatible`、`demo_mode=false`、`hybrid`。重新建立 USB 8000 转发后，手机用独立账号连接成功，设置页实际显示“我的 DeepSeek API Key”和“已配置 · deepseek-flash”。密钥输入为空、空输入的“验证并保存”按钮禁用、“移除我的 API Key”可见；未在界面显示已存密钥。应用停留在该设置页，临时息屏时间已恢复。

本轮安装验证没有发起模型调用，没有更换或删除已有 Key。此前的余额不足状态未重新请求上游确认，完整保存/更换/移除和真实对话的手机验收仍需另行完成。机器记录更新到 `data/private/personal-key-release-check.json`。

### 2026 年 11 月 4 日公网部署

经用户明确授权，将现有 SQLite 数据、删除账本及个人 Key 加密主密钥迁移到指定服务器。服务入口为 `https://robot.example.com/robot`，Caddy 通过 TLS-ALPN-01 申请可信证书并自动管理续期；既有 Nginx 继续服务 80 端口和原网站，API 不发布宿主机端口。部署使用 `infra/compose.public.yaml`，关闭演示账号、使用独立个人 Key，限制容器资源并配置重启策略。服务器资源有限，当前使用关键词检索，未加载本地中文向量模型。

Linux 镜像导入检查、SQLite 完整性及迁移前后记录数量校验通过，已存个人 Key 可解密。公网检查通过：可信 TLS、匿名业务请求拒绝、原连接口令登录、个人 Key 配置状态和 HTTPS 识别、会话与记忆接口、一次真实 DeepSeek 流式完成。该短请求关闭记忆整理，生成的会话标题为“公网部署连通验证”。此时模型请求成功，不能继续把旧的 402 记录视为当前余额状态。

电脑上的 8000 后端在最终数据快照时停止，公网服务独立运行。部署快照、发布信息及机器验证记录保存在忽略入库的 `data/private/deployment/`。本轮回归为 138 项 Python、36 项客户端、10 项隔离 HTTP 验收通过，PostgreSQL 专项因本机无服务跳过；这套公网部署使用 SQLite。

用户随后在手机设置中改用 `https://robot.example.com/robot`，使用原连接口令登录，并明确确认：拔掉 USB 后，分别使用 Wi-Fi 和移动流量发送消息，两次均收到完整回复。服务器只读核对发现部署后两条手机消息均为 `completed`，对应的两项记忆提取任务也已完成。网络类型和拔线状态依据用户实际操作确认；服务器消息元数据本身不区分 Wi-Fi 与移动流量。验收记录保存到 `data/private/deployment/phone-public-acceptance.json`，部署报告已更新为完成。

### 角色管理新版：已构建，待手机安装

本轮已加入默认灵幻新隆角色卡、7 条世界书、角色编辑与选择、Persona、V2 JSON 核心子集交换、会话场景、本轮使用记录、短期语气标签及消息/会话清理入口。默认角色为 roleplay，不读写现实记忆；关闭角色扮演模式后需新建会话才使用现实记忆。

ArkTS 检查覆盖 6 个文件、0 错误，保留 2 条已核对的 INTERNET 权限提示；52 项客户端测试通过。签名包为 `apps/harmony/entry/build/default/outputs/default/entry-default-signed.hap`，大小 426,511 字节，SHA-256 为 `dadbb5dede66fc37f671b8e7459fb07ae91aeb27734477571cb1e1fb1c36e99f`，ZIP 和 `ets/modules.abc` 检查通过。

本轮没有进行新角色包的手机安装或界面验收。本机后端此前已备份并升级到 v6，健康检查为 compatible、demo_mode=false、hybrid；本轮未调用真实模型，未验证新角色实际回答质量或当前额度。旧 402 与后续公网模型成功记录各自保留，不用本轮健康检查推断上游状态。

此 HAP 依赖新版角色接口，后端现已发布至公网 v6。**安装新包后，可沿用 `https://robot.example.com/robot` 和原连接口令，无需重配已保存的个人 Key。** 公网角色和世界书接口已核验，实际手机角色页面仍待验收。本地开发时仍可建立 USB 8000 反向转发，使用 `http://127.0.0.1:8000`；本机与公网数据不会自动同步。

连接、解锁并允许调试后，先更新安装并验证默认开场白和角色页，再测试角色作用域、世界书命中、Persona/场景、删除及停止/重试。需要现实记忆的项目使用 companion 会话；真实模型检查单独记录，已有 13 项演示手机结果不计入此次新功能验收。当前机器记录为 `data/private/character-release-check.json`。

2026 年 11 月 4 日随后新增内置艾拉，角色和 7 条世界书由后端下发，客户端源码及上述 HAP 未因此变更。本机已先备份，再升级至 v6 并重启，已核对原默认、人设及聊天数量保留；完整后端 198 项、客户端 52 项、隔离 HTTP 10 项通过，PostgreSQL 专项 1 项跳过。发布前只读检查曾确认公网为 v4；随后按用户要求，已更新为 `emotional-robot-api:20261104-140044`、v6、30 个接口路径。

此次公网升级先用隔离数据副本演练，再短停 API 冷备线上数据、账本和密钥后原地迁移；未上传本机数据库。公网验证通过原账号鉴权、Key 配置状态及 HTTPS 识别、原账号 2 个会话和 18 条消息与冷备正文哈希一致、原记忆及角色作用域保留、两卡六字段和各 7 条世界书；匿名业务请求返回 401。Caddy 容器保持原状，旧镜像及冷备保留。本轮未进行手机安装或真实模型请求，新角色 UI 与回复风格仍待单独验收。发布记录为 `data/private/deployment/redeployment-report.json`，备份与回退边界见[运维记录](operations.md#2026-年-11-月-4-日角色后端重新部署)。
