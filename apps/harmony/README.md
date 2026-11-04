# 心伴鸿蒙客户端运行指引

目标系统为 HarmonyOS 7.0.0，工程配置采用 API 26。华为官方页面将 HarmonyOS 7 标为 API 26。[华为开放能力说明](https://developer.huawei.com/consumer/cn/harmonyos-ai)

当前已提供原生 ArkTS 页面、Stage UIAbility、清单、资源与构建配置。聊天、历史会话、记忆确认和纠错、来源、版本、删除及连接设置均调用真实后端接口。2026 年 11 月 2 日已完成签名安装，11 月 3 日通过 13 项演示模式手机检查。新增个人 Key 设置页也已随最新签名包更新安装，独立账号连接、已配置状态及输入控件显示验证通过。

2026 年 11 月 4 日角色管理新版已实现并构建，新增默认灵幻新隆、7 条世界书、角色编辑/选择、聊天资料（Persona）、V2 JSON 核心子集导入导出、会话说明、本轮使用记录、语气状态及消息/会话删除。52 项客户端测试通过，ArkTS 为 6 个文件、0 错误。新 HAP 已签名生成，角色后端现已发布至公网 v6；本轮未进行新包手机安装或界面验收，此前手机验收不覆盖新界面。

## 构建与安装

下文的 `<deveco-root>`、`<device-id>` 和示例域名需要替换为自己的工具目录、手机标识与服务地址。

1. 使用已安装的 `<deveco-root>`，其中已包含 API 26 SDK。本机无需重新下载；其他电脑可从[华为官方下载页](https://developer.huawei.com/consumer/cn/deveco-studio/)安装配套版本。
2. 用 IDE 打开本目录，复制 `build-profile.json5.example` 为 `build-profile.json5`。当前工作区已经准备该文件。
3. 同步工程。当前已验证 `compileSdkVersion`、`compatibleSdkVersion`、`targetSdkVersion` 和工具链 `modelVersion` 均使用 `26.0.0`，配套 Hvigor 为 6.26.9。这里填写 SDK 的版本名称，不填系统营销名称 `7.0.0`。
4. 手机开启 USB 调试并连接电脑，在 Signing Configs 自动生成自己的调试签名。再到 Project/Product 选择 `default`，将其 Signing Config 设为已生成的 `default`，点击 Apply / OK。仅生成证书而未关联构建，仍会得到未签名包。实际 `build-profile.json5` 已忽略入库，避免签名资料进入仓库。
5. 同步依赖，执行 Build HAP，然后安装到已开启开发者模式的手机。
6. 打开设置页，填写后端地址及本应用的独立连接口令。真实模型模式下，在“我的 DeepSeek API Key”区域验证保存个人 Key 后开始聊天。

本仓库没有附带私有证书或 IDE 的二进制构建工具。签名成功后用于安装的包是 `entry/build/default/outputs/default/entry-default-signed.hap`；同目录的 `entry-default-unsigned.hap` 不能直接安装到手机。在项目根目录运行以下命令可复现检查和构建；CLI 首次安装步骤及版本记录见[SDK 安装记录](../../docs/sdk-setup.md)。

```powershell
powershell -ExecutionPolicy Bypass -File scripts/harmony.ps1 doctor -ToolchainRoot '<deveco-root>'
powershell -ExecutionPolicy Bypass -File scripts/harmony.ps1 check
powershell -ExecutionPolicy Bypass -File scripts/harmony.ps1 build
```

## 手机连接后端

当前公网服务地址为 `https://robot.example.com/robot`。在设置页填写该地址和原账号连接口令即可连接服务器，无需启动电脑后端或建立 USB 转发。服务器侧已验证 HTTPS、原账号及真实 DeepSeek 流式完成；用户确认手机拔线后，Wi-Fi 和移动流量均收到完整回复，服务器也核对两条手机消息均已完成。以下局域网和 USB 说明保留用于本地开发。

上述手机公网聊天记录属于此前版本。**本轮角色后端现已发布至 v6，原账号、历史、角色卡及世界书接口已通过公网核验。** 安装本轮新 HAP 后，可在设置页沿用 `https://robot.example.com/robot` 和原连接口令，无需重配已有 Key；新角色页面仍待手机实机验收。本地开发仍可建立 USB 8000 反向转发，在设置页使用 `http://127.0.0.1:8000` 连接本机 v6 后端。本机与公网数据不会自动同步。

在同一局域网联调时，后端以 `--host 0.0.0.0` 启动，手机填电脑的局域网地址，例如 `http://192.168.1.10:8000`，并根据本机防火墙规则允许该端口。手机中的 `127.0.0.1` 指向手机本身，不是开发电脑。

公网服务使用 HTTPS；客户端仅允许回环和私网地址使用 HTTP 联调。默认演示口令来自后端 `.env` 的 `ROBOT_DEMO_TOKEN`，正式用户使用 `robot create-user` 签发的独立口令。此处不填写 DeepSeek Key。

连接后出现个人 Key 设置区域，支持验证保存、更换和移除。Key 不保存在手机 Preferences，提交、切后台、断开时清空输入；后端按账号加密存储。修改 Key 需要 HTTPS 或 USB 回环连接，普通 LAN HTTP 无法提交。账号切换先点“断开”；不同账号的聊天、记忆和 Key 配置分别读取，未配置个人 Key 时不会使用其他人的额度。

若 SDK 的网络安全策略拒绝本地 HTTP，使用可访问的 HTTPS 开发入口，或按所选 SDK 文档设置仅限调试的网络策略，不关闭 TLS 证书校验。

## 角色和聊天管理

连接新版后端后，默认选择当前账号的灵幻新隆角色，可从聊天页“角色”或底部“角色”页编辑六字段、默认角色、模式及世界书绑定。默认卡的官方事实与原创对话说明见[资料来源](../../services/api/src/emotional_robot/presets/SOURCES.md)，[V2 JSON 文件](../../assets/characters/reigen.v2.json)可粘贴到角色页导入。

新版后端现也提供《可塑性记忆》的艾拉，包含六字段、原创开场白和 7 条世界书，可在角色列表选择，也可自行设为默认。已有账号升级时保留原默认选择和编辑内容。预置由后端下发，继续使用本轮角色管理 HAP；可移植卡为 [isla.v2.json](../../assets/characters/isla.v2.json)。

默认使用角色扮演模式，不读写现实长期记忆。若希望角色使用现实记忆，在角色页关闭“角色扮演模式”、保存并新建会话；已有会话的模式保持不变。历史会话会恢复原角色，记忆查询和手动记忆跟随当前角色。

角色页可编辑世界书和“聊天资料”，导出的 JSON 显示在文本框中，可长按复制；当前支持 V2 六字段和内嵌世界书核心子集，未支持字段会提示。聊天页“本轮使用”显示实际采用的设定和预算信息；会话说明只用于当前会话。“自然、倾听、平静、轻快”为可重置的临时语气标签，完整表情动画尚未实现。

聊天页展开“会话”可删除单条消息、当前会话或全部聊天。确认框会说明来源派生记忆、摘要和其他会话助手回声可能被清理；角色卡、世界书、Persona 和独立手动记忆保留。角色归档/删除与清理聊天是独立操作。

本轮签名 HAP 为 426,511 字节，SHA-256 为 `dadbb5dede66fc37f671b8e7459fb07ae91aeb27734477571cb1e1fb1c36e99f`，ZIP/字节码检查通过，后端重新部署未改变此包。本轮没有进行新包手机安装或真实模型请求，实际角色语气和新界面操作需单独验收，详见[SDK 记录](../../docs/sdk-setup.md)。

## 客户端取舍

- 口令仅保存在进程内存，服务地址通过 Preferences 保存；重新打开需重新输入口令。
- 会话和记忆以服务端为准，端侧不保存聊天正文；离线阅读与加密缓存尚未实现。
- DeepSeek 新记忆显示为待确认，确认后才进入长期召回。
- 删除会展示影响范围，先停止使用，再等待后台清理。版本、来源和列表在成功后刷新。
- 停止回复会销毁当前流请求；服务端中断或上下文变化会作为错误处理，不显示完成。
- 切到后台会停止当前回复，返回前台后同步服务端会话和记忆。未完成的助手文本只是预览，不会当作已保存回复保留。
- 发送失败可用“重试上一条”沿用请求编号，已完成消息会回放；服务端返回 409 时恢复原文，用户确认后再发送。聊天页“刷新”可手动同步。
- 连接、新会话与恢复期间会阻止重复提交，迟到的旧流和旧历史请求不能覆盖新回复。
- 当前会话列表最多读取 100 条，记忆页最多读取 200 条；更大规模的分页界面留到后续。

客户端网络适配依据平台的 `requestInStream`、`dataReceive` 与增量 TextDecoder API；纯 SSE 分帧模块通过 Node 测试，平台网络回调时序仍须真机核实。[网络 API](https://github.com/openharmony/docs/blob/master/en/application-dev/reference/apis-network-kit/js-apis-http.md)

## 此前版本的手机验收记录

以下保留 11 月 3 日当时的测试结果、地址和限制；公网切换结果见前文，角色新版状态见“角色和聊天管理”。

2026 年 11 月 3 日新增 `dataEnd` 与 HTTP 状态的联合完成判断，并修正无请求体调用应省略 `extraData` 的 API 26 要求。25 项客户端回归通过，API 26 检查和签名打包通过。手机累计 13 项检查通过，包括删除修复复验、慢速流停止、后台恢复、临时服务不可用后的重试。后续实测使用 USB 转发，当前手机地址为 `http://127.0.0.1:8000`；数据线和调试连接必须保持。直接访问电脑局域网地址本轮超时，原因仍待排查。真实 DeepSeek、无线网络切换等场景另行验收。

当前电脑重新建立 USB 转发可运行 `hdc -t '<device-id>' rport tcp:8000 tcp:8000`；其他设备使用自己的调试序列号。这里的手机回环地址依赖该转发，不适用于脱离 USB 后的局域网连接。完整后端业务可在仓库根目录运行 `.\.venv\Scripts\python.exe scripts/acceptance.py`。

2026 年 11 月 3 日个人 Key 设置页已通过 36 项客户端回归、ArkTS 检查（0 错误）及签名构建。用户重新允许调试并解锁后，最新 `entry-default-signed.hap` 更新安装、启动成功；通过 USB 转发连接独立账号，手机显示“我的 DeepSeek API Key”和“已配置 · deepseek-flash”，密钥输入为空、保存按钮在空输入时禁用。应用停留在设置页，可直接更换个人 Key。本轮不发起模型请求，余额不足尚未复验；保存、更换、移除的完整手机流程另行记录。后端已切换真实模型与独立账号，旧演示口令已停用。
