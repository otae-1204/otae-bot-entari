# 明日方舟：终末地（plugins/endfield）

终末地的公开资料查询（干员、武器、装备、关卡、图鉴）和绑定森空岛或 SKPORT 账号后的个人数据（签到、日常、抽卡、挑战记录等），以及群内匿名统计和国服公告提醒。本页是索引，细节见各详细文档。

## 指令入口

根指令 `/ef`，别名 `/zmd` `/终末地` `/endfield`，四者等价；指令统计里合并显示为 `/ef`。另有四个快捷指令：

| 快捷指令 | 等价于 |
|---|---|
| `/efop` `/efoperator` `/终末地干员` | `/ef 干员 …` |
| `/efwp` `/efweapon` `/终末地武器` | `/ef 武器 …` |
| `/efeq` `/efequipment` `/终末地装备` | `/ef 装备 …` |
| `/efs` `/efsearch` `/终末地搜索` | `/ef 搜索 …` |

`/ef`、`/ef 帮助`（`help` `h` `?`）发送帮助图；帮助图内容来自 `scripts/help_pages.json` 的 `endfield` 页，渲染不可用时回退为文字帮助（`catalog/commands.py` 的 `format_help`）。

下表 `[账号]` 可填编号、昵称、完整 UID 或至少四位的 UID 尾号，也可以直接粘贴群聊卡片上的 `****1234`。尾号重复时，请用完整 UID 或账号编号。

## 国际服个人查询

私聊发送 `/ef 绑定`，选择 `2`，按[国际服绑定步骤](endfield_binding.md#国际服绑定)添加亚服或欧美服角色。绑定多个角色时，下列例子中的 `2` 是账号列表里的编号，请替换成你的国际服角色编号。

用 `/ef 账号` 核对角色编号。两区共用 SKPORT 登录，游戏记录按区服分别查询。流水的“今天”“昨天”和指定日期、抽卡记录与挑战记录的日期按[服务器时间](https://endfield.gryphline.com/zh-tw/news/5290)显示，亚服为 UTC+8，欧美服为 UTC−5。自动签到按机器人设置的北京时间运行，当日签到结果以社区回执为准。

| 要查的内容 | 示例 | 使用说明 |
|---|---|---|
| 养成统计 | `/ef 养成统计 2` | 按 SKPORT 当前可见的干员和武器估算投入。档案不完整时只统计已返回的部分。 |
| 资源流水 | `/ef 资源流水 2 --资源 嵌晶玉` | 刷新时备份三种货币，筛选只影响展示。按版本查询可发送 `/ef 流水 2 1.7`，超出官方查询期限时只查本地归档。 |
| 影拓丰碑 | `/ef 影拓 账号 2` | 查看当前主题进度。查询往期主题用 `/ef 影拓 历史 账号 2`。 |
| 战争回响 | `/ef 回响 账号 2` | 查看当前赛季和轮换。查询往期赛季用 `/ef 回响 历史 账号 2`。 |

如果绑定回复提示 SKPORT 连接异常，已通过 Gryphline 验证的角色仍可查抽卡和资源流水。养成、影拓和回响需要等 SKPORT 恢复。

## 子命令

| 分组 | 指令（主要别名） | 说明 | 详细文档 |
|---|---|---|---|
| 账号 | `/ef 绑定`（`添加账号`）、`/ef 主账号 <编号>`、`/ef 解绑 <编号>` | 私聊绑定国服或国际服。国服支持森空岛 Token 和短信验证，扫码仅限 QQ 官方机器人。亚服和欧美服使用 SKPORT Token | [endfield_binding.md](endfield_binding.md) |
| 账号 | `/ef 账号 [账号]` | 账号概览图（干员、武器装备、技能与潜能）。1600 宽 Afterglow 卡（`rendering/account_detail.py`）：表头头像与“N 位干员”、理智 / 日常 / 周常 / 通行证 / 货币统计块、每位干员一行（星级彩色标签、武器、四个技能、装备与道具、套装）；超过 60 位干员分页，页码写在页脚右侧 | — |
| 账号 | `/ef 账号 基建 [账号]` | 据点产出、票据库存与干员心情。一张 1600 宽 Afterglow 卡（`rendering/account_base.py`）：“据点存票”按地区分组（地区色竖条），每个据点一格（派驻干员头像、存票与上限、进度条、增长速度与预计满仓、实测可信度标签）；“帝江号心情”舱室两列成对，每位干员一行（心情技能、三档颜色的心情条、工作 / 回满 / 消耗）；不分页 | — |
| 账号 | `/ef 练度 [干员] [编号]` | 不填干员可查看账号养成总览（`rendering/build_overview.py`）。指定干员可查看养成评级、当前配装和提升建议（`rendering/build_operator.py`）。群聊中 @ 一位群友可查询其主账号 | — |
| 排行 | `/ef 练度 排行 [干员\|理智\|评级] [群内\|全局] [刷新]` | 查看账号或单干员练度榜（`rendering/build_ranking.py`）。账号榜默认按主力 9 人综合均分排行，计入角色潜能、武器潜能与武器星级。群聊默认查本群，私聊默认查全局。全局榜仅显示查询者主账号的昵称和头像。群主、群管理员可刷新本群，机器人管理员可刷新本群或全局 | — |
| 账号 | `/ef 养成统计 [账号]`（`资源消耗`） | 养成消耗与材料总览。两张 1600 宽 Afterglow 卡（`rendering/investment.py`）：第一张投入总览统计块、五类投入的理智占比分段条与五格、未计入项状态行；第二张材料明细（可折算理智 / 非理智两组）与前 10 干员排行（星级彩色标签、本体 / 技能 / 武器 / 合计理智）；页码写在页脚右侧。第一页单独列出基质蚀刻和装备精锻的预估消耗，不计入理智 | — |
| 资源 | `/ef 版本资源 [版本号\|全部\|常驻] [档位]`（`版本玉`、`资源统计`、`resources`） | 无需绑定。单版本和“全部”可选零氪、小月卡或大小月卡，默认零氪。“常驻”查看新账号常驻奖励，不区分档位 | [资源统计](endfield_resource_stats.md) |
| 资源 | `/ef 攒抽 [账号] [目标] [档位]`（`攒抽估算`、`存抽`、`budget`） | 估算目标日期前可用抽数和保底缺口。活动已领完时加 `--已清` | [攒抽估算](endfield_resource_stats.md) |
| 资源 | `/ef 资源流水 [账号] [版本号\|日期…]`（`流水`） | 查询国服、亚服和欧美服的源石、嵌晶玉、武库配额收支，默认近一个月。支持按版本号、`-d N`、`-a`、`--资源`、`--类型` 筛选。群聊中 @ 一位群友可查询其主账号。后台每 3 天归档一次 | [流水查询](endfield_resource_stats.md) |
| 签到 | `/ef 签到 [全部\|账号]` | 森空岛每日签到，默认全部；同时绑定了明日方舟时一并签到并合成一张图 | [endfield_attendance_card.md](endfield_attendance_card.md)、[unified_signin.md](unified_signin.md) |
| 签到 | `/ef 自动签到 <开启\|关闭\|状态\|通知 …>` | 森空岛双游戏统一每日自动签到与私聊简报订阅（与 `/ak 自动签到` 共用同一订阅） | [auto_signin.md](auto_signin.md) |
| 日常 | `/ef 日常 [全部\|账号]`（`每日` `仪表盘`） | 理智、活跃度、每周事务、通行证 | [endfield_daily_dashboard_ui.md](endfield_daily_dashboard_ui.md) |
| 探索 | `/ef 探索 [账号]`（`/ef 账号 探索`） | 全部地区六类收集进度。1280 宽 Afterglow 卡（`rendering/exploration.py`）：表头总体收集度、六类合计统计块、按大区分组的地区行（地区色竖条、缩略图、六格已收集 / 总量）；每页 24 个地区，页码写在页脚右侧 | [endfield_exploration.md](endfield_exploration.md) |
| 抽卡 | `/ef 抽卡 [账号]`、`/ef 抽卡同步 [账号] [--full]` | 同步记录并生成分析卡，超过 `gacha_forward_above` 张合并转发。1920 宽 Afterglow 卡（`rendering/gacha_analysis.py`，版面模型在 `gacha/draw.py`）：总览四格、特许 \| 武器 \| 重构（+ 其他寻访）三栏（无重构两栏），每个池一张白卡（角色池半幅立绘淡出、武器池小图标、CURRENT、保底格、54 高出货行、“歪”红标、免费十连单列）；按版面高度分页，页码写在页脚右侧；出图服务不可用时回退 v1 | [endfield_gacha_card_v3.md](endfield_gacha_card_v3.md) |
| 抽卡 | `/ef 抽卡记录 [账号] [页码] [--池 名称]` | 分页查看抽卡明细 | — |
| 抽卡 | `/ef 抽卡导入 [账号]`、`/ef 抽卡导出 [账号]` | 仅私聊；支持导入已签名的 AKEGF v1.2 JSON 文件或通过验证码导入小黑盒历史统计，导出 AKEGF v1.2 / v1.1 抽卡记录文件 | [endfield_gacha_akegf_plan.md](endfield_gacha_akegf_plan.md) |
| 挑战 | `/ef 影拓 …`、`/ef 回响 …` | 影拓丰碑 / 战争回响的当期进度、历史、指定关卡记录；群聊末尾 @群友 查对方主账号。影拓丰碑采用 Afterglow 卡（`rendering/monument.py`，与回响共用的部件在 `rendering/challenge_common.py`），包含总览 1600 宽（表头右侧当期奖章；左栏主题海报与通关进度，右栏“# \| 关卡 \| 普通 \| 苦难”对照表与历届主题四列小卡）、单关详情 1280 宽（表头右侧最高通关记录；双档记录卡、关卡档案（本档独有条目标红）、通栏敌方情报）、历史 1280 宽（每页两个主题，页码写在页脚右侧）；强调色 #ffb300，苦难 #d6453a。战争回响同样采用 Afterglow 卡（`rendering/war_echoes.py`，全套 1280 宽），包含总览（表头右侧官方赛季评级章；当前轮换每个关卡组一张卡，炭灰卡头 + #3d7fd1 蓝线写组名、最高通关档、官方星标与用时，下面配队；荣誉记录一条四列炭灰横带）、单关详情（表头右侧最高通关记录与星标；三档记录卡、关卡档案（本档独有条目按该档身份色标出）、通栏敌方情报）、历史（一个赛季一页，轮换由新到旧，当前轮换带“当期”，页码写在页脚右侧）；强调色 #2c63a8，残酷 #d6453a。两种玩法“没有记录”的查询回执也在 `challenge_common.py`（各采用本玩法的表头与强调色）。`account/challenge/draw.py` 仅保留共用的文字整理 | — |
| 使用率 | `/ef 影拓 使用率 …`、`/ef 回响 使用率 …`、`/ef 使用率 刷新 [群内\|全局]` | 本群（或全局）已绑定成员最佳记录阵容的干员使用率（`plugins/endfield/usage`）；刷新需群管或机器人管理员。Afterglow 卡（`rendering/usage.py`）：单关卡与历史总使用率是 1080 宽单栏排行（前 8 名、前三金银铜名次、星级彩色标签、深灰条与第一名强调色，其余折成一行；另一块常用队伍前 3 支）；当期总览是“干员 × 关卡”对照表（按各关平均使用率取前 8 名，每关最高那格浅强调底），不超过 5 关 1080 宽，6 关起 1600 宽、格内只留百分比，超过 9 关均分成几页；样本不足的关卡不进表，页脚写明隐藏了几关。影拓强调色 #ffb300，回响 #2c63a8（表头底线 #3d7fd1） | — |
| 持有率 | `/ef 持有率 [群内\|全局]`、`/ef 持有率 刷新 [群内\|全局]` | 匿名干员持有率；群聊默认本群，私聊默认全局。1600 宽 Afterglow 卡（`rendering/ownership.py`），拆成几张：总览（样本概况、6 星收集概况与“每人持有几名”分布、平均收集率），之后每个有样本的服一张列表（6 星单栏排行带潜能条，4 / 5 星折叠成头像格）；只有一个服时不显示总计与空服，页码写在页脚右侧 | [endfield_ownership_stats_renderer.md](endfield_ownership_stats_renderer.md) |
| 奖章 | `/ef 奖章`、`/ef 奖章 刷新`、`/ef 奖章 缺章 [账号]` | 蚀刻章总数与新增、同步 AKEData、个人缺章检查 | [endfield_medal_guide.md](endfield_medal_guide.md) |
| 档案 | `/ef 档案`、`/ef 档案 刷新`、`/ef 档案 收集 [账号]`、`/ef 档案 <名称>` | 档案总数与新增、个人收集进度、条目详情 | [endfield_archive_guide.md](endfield_archive_guide.md) |
| 资料 | `/ef <关键词>`、`/ef 干员\|武器\|装备 [名称]`、`/ef 搜索 <关键词>` | 资料卡与目录；默认优先使用 AKEData（未命中或异常时干员与武器依次回退 FZ Wiki、Warfarin Wiki，装备回退 FZ Wiki），也可通过 `--source fz\|akedata\|warfarin` 指定数据源，`--rarity` 筛品阶 | — |
| 关卡 | `/ef 关卡 [名称] [变体\|总览]`（`副本`） | 关卡资料，仅使用 AkeData。不带名称时输出关卡资料目录，采用 Afterglow 卡（`rendering/stage_catalog.py`，与关卡详情共用的部件在 `rendering/stage_common.py`），1600 宽，表头右侧可查询关卡数；核心玩法与“其他玩法”各一块面板，单系列玩法 6 列格子，影拓丰碑按期（新到旧）、其他玩法按官方系列分行；整组同一推荐等级时只写在小节计数里，等级 0 不写；同名关卡按活动名（“危机合约 浸蓝测试作战”）、引导局后缀（“谷地像差（引导）”）区分，其余编号（“武陵城 2”），详情与匹配使用同一名称，“危机合约 浸蓝”这类短写法也能命中。放不下一张图（逻辑高 4000）时按算出的高度分页，页码在页脚右侧。关卡详情 / 总览同样采用 Afterglow 卡（`rendering/stage_detail.py`），1280 宽，包含变体分段胶囊、统计条（理智消耗 0 与内部 ID 不写）、唯一首领时首领档案（5 列元素抗性块、失衡参数与失衡节点条），多敌人时两列敌人卡与元素 / 失衡轻表，首通奖励使用官方物品图标，变体对比轻表；只出一张图 | — |
| 图鉴 | `/ef 物品\|道具\|敌人\|词条 [名称]` | 百科图鉴，仅使用 AkeData | — |
| 配装 | `/ef 配装 [干员 武器 装备… 角色潜能N 武器潜能N]` | 配装模拟；不带参数时交互输入 | — |
| 速算 | `/ef 速算 <等级+效果> <技艺强度>` | 腐蚀 / 导电 / 碎甲伤害速算，如 `/ef 速算 2腐蚀 200` | — |
| 日历 | `/ef 版本日历`（`日历`） | 当前版本活动与关卡开放日程 | [endfield_version_calendar.md](endfield_version_calendar.md) |
| 公告 | `/ef 公告 …`（`活动提醒`） | 订阅国服活动公告并提前提醒；`/ef 公告 帮助` 查看子命令 | [endfield_announcements.md](endfield_announcements.md)、[endfield_notification_rules.md](endfield_notification_rules.md) |
| 随机 | `/ef 随机`（`/zmd 随机` `random`） | 随机一条公开 Wiki 资料，无需绑定 | [endfield_random_wiki.md](endfield_random_wiki.md) |
| 其他 | `/ef 数据源` | 数据源说明 | — |
| 管理 | `/ef dev …`、`/ef 别名 添加 …` | 仅限 SUPERUSER，其他用户看到“未知指令” | — |

首次查询公开资料时可能先回复一条冷启动提示，见 [endfield_cold_start_notice.md](endfield_cold_start_notice.md)。

## 配置

配置位于 `entari.yml` 的 `plugins: plugins.endfield:` 段（对应 `plugins/endfield/config.py`）。

| 键 | 默认 | 说明 |
|---|---|---|
| `credential_key` | 空 | 账号凭据加密密钥（密钥，`.env` 的 `ENDFIELD_CREDENTIAL_KEY`，Base64 编码的 32 字节）；留空时禁用绑定与凭据读取 |
| `skport_proxy` | `auto` | 仅控制国际服社区 `zonai.skport.com` 的连接。见[代理设置](endfield_binding.md#skport-代理设置)。 |
| `gacha_layout` | `v3` | 抽卡分析版式：`v3`（Afterglow）或 `v1`（旧版 Playwright 两栏，供回滚使用） |
| `gacha_forward_above` | 3 | 抽卡分析图超过几张改为合并转发（0 = 关闭） |
| `gacha_show_standard` | true | 是否展示基础寻访卡片 |
| `akegf_signing_key` | 空 | 抽卡导出 AKEGF v1.2 签名私钥（密钥，`.env` 的 `ENDFIELD_AKEGF_SIGNING_KEY`，RSA PEM 或其 DER 的 Base64）；留空时导出未签名的 v1.1 |
| `gacha_rerun_side` | `right` | 重构侧栏位置：`right` 或 `left` |

## 数据

数据文件位于 `data/endfield/` 目录下：

| 文件 | 内容 |
|---|---|
| `endfield.db` | 绑定凭据（加密）与角色、抽卡记录与 AKEGF / 小黑盒导入、资源流水、用于持有率的干员快照、练度评估快照、影拓 / 回响记录（使用率来源） |
| `announcements.db`、`notification_receipts.db` | 公告订阅、提醒任务与投递回执 |
| `medal_snapshot.json`、`archive_snapshot.json` | 奖章 / 档案版本对比基准 |
| `resource_snapshot.json` | 版本排期和公开奖励缓存，不含个人数据 |
| `collection_refresh.json` | 奖章 / 档案刷新状态 |
| `image_cache/` | 抽卡图片资源缓存 |

练度榜从 `endfield.db` 的 `build_account_snapshots`（账号榜）和 `build_operator_snapshots`（单干员榜）读取数据。榜单缺少自己的记录时，发送 `/ef 练度` 更新。查询账号详情、养成统计和刷新持有率时也会更新练度。若养成表尚未收录部分干员，可在资料更新后重新查询。

插件自带静态资源在 `plugins/endfield/assets/`，别名表 `plugins/endfield/alias_data.json`。

## 推送与定时任务

| 任务 ID | 周期 | 内容 |
|---|---|---|
| `endfield_announcement_reminders` | 1 分钟 | 检查到期的公告提醒并推送 |
| `endfield_ownership_refresh` | 10 分钟 | 补齐到期的持有率快照 |
| `endfield_ownership_catalog_refresh` | 6 小时 | 刷新用于持有率的干员目录 |
| `endfield_currency_archive` | 6 小时 | 按角色、区服和币种补齐距上次成功归档满 72 小时的流水 |
| `endfield_usage_refresh` | 10 分钟 | 补齐到期的使用率快照 |

仅公告提醒会主动发送消息：经 `otae_bot.delivery.deliver` 发送，显式指定订阅时记录的平台与机器人账号；该账号离线或本群关闭了 `endfield` 功能时延后，不切换账号。签到等结果只在指令会话内回复。

## 详细文档

- 各子命令说明见上表所列功能文档。
- [../operations/endfield_ownership_stats_operations.md](../operations/endfield_ownership_stats_operations.md) 说明持有率运维。
- [../operations/endfield_gacha_batch_scripts.md](../operations/endfield_gacha_batch_scripts.md) 说明抽卡批处理脚本。
- [status_and_usage_stats.md](status_and_usage_stats.md) 说明指令统计及 `/ef` 子命令的统计口径。
- 外部接口与数据文档包括 [../reference/skland_endfield_personal_api.md](../reference/skland_endfield_personal_api.md)、[../reference/skland_endfield_public_query.md](../reference/skland_endfield_public_query.md)、[../reference/akedata_data_access_guide.md](../reference/akedata_data_access_guide.md)、[../reference/endfield_warfarin_wiki.md](../reference/endfield_warfarin_wiki.md)、[../reference/fz_wiki_open_api_summary.md](../reference/fz_wiki_open_api_summary.md) 与 [../reference/skland_medal_id_mapping.md](../reference/skland_medal_id_mapping.md)。
