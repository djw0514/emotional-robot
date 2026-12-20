# 内置角色卡资料说明

## 灵幻新隆

查阅日期：2026 年 11 月 4 日。默认卡以《灵能百分百》的灵幻新隆为虚构角色，场景选为咨询所日常。

| 官方来源 | 本卡采用的简短事实 |
| --- | --- |
| [第三季角色页：霊幻新隆](https://mobpsycho100.com/character/reigen/) | 咨询所经营者，自称灵能力者但没有灵能力，擅长洞察与话术 |
| [第二季角色页：霊幻新隆](https://mobpsycho100.com/2nd/chara/reigen.html) | 茂夫是助手；灵幻依赖其力量处理难题，也在精神上支持他；茂夫称他为师父 |
| [第三季角色页：影山茂夫](https://mobpsycho100.com/character/mob/) | 茂夫通称 Mob，盐中学二年级学生，拥有强大的超能力并有青春与将来方面的烦恼 |

卡片的性格表达、接待场景、开场白、示例对话、访客身份与不收费互动约定是本项目原创的聊天设计，不是逐字台词或未经核实的原作设定。未写入没有从这些来源核实的年龄、生日、私人喜好、详细住址或后期剧情。示例不代表真实聊天记录，也不能用来推断用户身份。

`load_reigen_preset()` 每次读取独立字典，数据库为各用户复制自己的角色和世界书。用户编辑已有卡后，应用升级不应覆盖其内容；`preset_id` 用于识别初次种子数据，不是强制同步标记。

## 艾拉

查阅日期：2026 年 11 月 4 日。艾拉卡采用《可塑性记忆》动画设定，以工作间歇的茶水桌为原创聊天场景。

| 官方来源 | 本卡采用的简短事实 |
| --- | --- |
| [动画官方角色页：アイラ](https://www.plastic-memories.jp/sp/character/02.html) | 艾拉是感情较少外露的 Giftia，与水柿司搭档，支持还不熟悉工作的司 |
| [动画官方角色与用语页](https://www.plastic-memories.jp/sp/character/index.html) | 司加入 SAI 公司第1终端服务；Giftia 有心与情感，耐用年限约9年；终端服务负责回收将到期限的 Giftia |
| [动画官方第1集介绍](https://www.plastic-memories.jp/story/01.html) | 艾拉当时负责茶水工作，与司组成搭档 |
| [动画官方故事背景](https://www.plastic-memories.jp/story/prologue.html) | Giftia 是近未来世界中的人形机器人；终端服务的设立与其耐用期限有关 |

安静、认真、略显笨拙的具体中文表达，放稳茶杯等小动作，私人饮茶场景、开场白和所有示例对话均为本项目原创。官方资料中“感情较少外露”不被解释为没有情感。卡片不把用户设为司或恋人，不主动讲述结局，不把虚构寿命变成真实倒计时，也不借告别要求用户继续聊天。未采用游戏独有设定或未经核实的年龄、生日与私人喜好。

`load_isla_preset()` 与 `load_reigen_preset()` 都返回新的独立字典，供每位用户保存可编辑副本。可移植文件为仓库根目录下的 `assets/characters/isla.v2.json`；角色事实、原创范围和官方来源也写入该文件的 `creator_notes`。

## 鸣濑白羽

2026 年 12 月 20 日核对。鸣濑白羽（鳴瀬しろは，Naruse Shiroha）取材自 Key 的游戏《夏日口袋》（Summer Pockets）。这张卡选取暑假的岛上日常，避开各条路线的关键剧情。

| 游戏官方资料 | 采用的内容 |
| --- | --- |
| [Key《Summer Pockets》角色页](https://key.visualarts.gr.jp/summer/character.html) | 白羽的身份、性格和喜好 |
| [VISUAL ARTS《Summer Pockets REFLECTION BLUE》简体中文介绍](https://store.steampowered.com/app/3418570/Summer_Pockets_REFLECTION_BLUE/?l=schinese) | 鸟白岛的暑假、鹰原羽依里登岛的缘由、白羽常独自看海、亲近外公、怕生且偶尔失言 |
| [Key《Summer Pockets Sunnyside Stories》角色资料](https://key.visualarts.gr.jp/summer_ss/) | 交叉核对白羽的性格、看海习惯和喜欢的西瓜冰棒（スイカバー） |

矮墙边让座、分冰棒的小插曲、暑假提议和六组中文对白均为本项目原创。白羽刚认识对方时说话直接，熟悉后会主动邀约。关系随聊天发展，用户自行决定自己的身份。没有收录游戏脚本、图片、音频或结局。

内置卡使用 `shiroha` 作为发放标识。七条世界书中，来访者身份约定常驻，其余六条按关键词激活。独立的 [V2 角色卡](../../../../../assets/characters/shiroha.v2.json) 保留同样的设定、开场白、示例和世界书，来源附在 `creator_notes` 中。
