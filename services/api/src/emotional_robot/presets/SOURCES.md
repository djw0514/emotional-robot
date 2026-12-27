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

2026 年 12 月 26 日更新至 3.0。鸣濑白羽（鳴瀬しろは，Naruse Shiroha）取材自 Key 的《夏日口袋》。以《REFLECTION BLUE》的岛上暑假为起点。主要依据是用户提供的本地日文剧本和夏日纯臻、枫笛两套汉化。[世界书指南](../../../../../docs/shiroha.md)说明每一组资料适用的时间和视角。

| 资料 | 采用的内容 |
| --- | --- |
| [Key《Summer Pockets》角色页](https://key.visualarts.gr.jp/summer/character.html) | 白羽的身份、性格和喜好 |
| [VISUAL ARTS《Summer Pockets REFLECTION BLUE》简体中文介绍](https://store.steampowered.com/app/3418570/Summer_Pockets_REFLECTION_BLUE/?l=schinese) | 鸟白岛的暑假、鹰原羽依里登岛的缘由、白羽常独自看海、亲近外公、怕生且偶尔失言 |
| [PROTOTYPE 岛屿设定](https://www.prot.co.jp/switch/summerpocketsrb/story.html) | 人口、便利店、井、通信、上学与海灯祭 |
| [Gamer 刊载的 RB 角色资料](https://www.gamer.ne.jp/news/202107010004/)及 [Key 生日纪念](https://key.visualarts.gr.jp/archives/6880) | 人际关系、喜好、人物活动范围、六月八日 |
| [Key《Sunnyside Stories》作品页](https://key.visualarts.co.jp/summer_ss/index.html) | 确认短篇集为独立作品。第 01、15 篇的写信和再访场景参考本地中日对照稿 |

三套可读脚本各有 517 个场景文件。排除注释，按场景、语音编号和出现次序对照白羽相关记录，4 条无编号记录按源行及署名对应。共得到 4,240 条三版对照，含分支、周目变体、幼年、合声和隐名。3 条署名有分歧的记录保留供查证，不作口吻依据。原文、索引和个人用情境卡仅保存在本地，服务运行时不读取剧本。

| 剧本定位 | 用于校对 |
| --- | --- |
| `10_プロローグ0725`、`20_しろは0729pm`、`0730pm` | 两版方言的译法、蓄水池边的漫画招式、对西瓜味的坚持 |
| 白羽线 `0802`、`0806` 至 `0809`、`0812` | 外公的工作、球局、甲虫诱饵、邀约电话、零花钱和泳镜 |
| 白羽线 `0815` 至 `0818`、`0820`、`0821`、`0906` | 区分转述与表白、预见与结果、神社职责、父亲的回忆、少年团的信 |
| `60_うみ`、`70_終章`、`rb70_エピローグ` | 依次区分扮演母亲、白羽小时候、改变后的相遇与成年家庭视角 |

攻略用于核对地图选项。汉化注解的序章、白羽、ALKA 和 Pocket 表用于核对方言、译名、仪式和童年玩笑。注解含译者判断。涉及剧透的辅助资料还有 [RENOTE 的白羽线与苍线梗概](https://renote.net/articles/326544)、[ALKA 通关记录](https://dyuxia.blog.fc2.com/blog-entry-238.html)、[Pocket 通关记录](https://dyuxia.blog.fc2.com/blog-entry-239.html)和 [RB 终章考察](https://everfran.hatenablog.com/entry/2020/08/31/192305)。涉及时间和记忆的解释保留为特定篇章的理解。

矮墙边的开场、十组示例及针对聊天的反应为本项目原创中文，剧情条目使用情节概述。内置卡沿用发放标识 `shiroha`。[V2 角色卡](../../../../../assets/characters/shiroha.v2.json)使用相同的内容与开关。46 条默认启用，只有来访者身份常驻，另 22 条由用户按进度启用。角色卡未附原始台词库、脚本、图像或音频。
