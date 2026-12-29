# 终末地资源统计与攒抽估算

更新日期：2026-12-29（Asia/Shanghai）。状态：计划（渲染层与单测已就绪，后端与指令接入待开发）。

## 1. 功能目标与核心约束

本功能为 `plugins/endfield` 提供公开版本资源统计、开服至今历史汇总与个人攒抽估算，输出统一采用 Afterglow Bot 卡片（不建设网页前端）。

核心约束如下：

1. **新版本零手动维护**：1.6 及后续版本的资源核算全部从 AKEData、官网公告与 OEM 公开静态数据自动派生，不按版本人工维护 JSON 数值表；仅对 1.0～1.5 早期缺失官网公告与特殊开服补偿保留一份一次性冻结历史补丁。
2. **默认零氪包含源石配给**：协议通行证“源石配给”线（消耗 29 源石、返还 32 源石，净得 3 源石）视为所有玩家默认解锁，计入零氪基准。
3. **合计口径严格分列**：
   - 嵌晶玉（`500 玉 = 1 抽`）、衍质源石（`1 源石 = 75 玉`，折合 `0.15 抽`）、通用特许券、单池限时券与普池基础券分列统计。
   - 普池基础券单独展示为 `普池 N 抽`，不混入限定抽数与限定保底。
   - 信用商店（`25 玉/天`）与森空岛月签（`260 玉/月`）默认隐藏且**始终不计入**版本合计、历史累计与个人保底；仅在用户显式指定参数时作为独立的“合计外奖励”区块展示。
4. **个人活动进度诚实拆栏**：森空岛接口不暴露普通限时活动的领取状态，个人攒抽估算将剩余收益拆分为“确定剩余”与“进行中待自核”两栏，以 `[保守底线～含进行中上限]` 区间展示，并提供 `--已清` 参数一键折叠待自核项。
5. **零误差基线**：1.0～1.7 全历史衍质源石已实现 8/8 版本零误差（共 326 颗）；1.7 当期版本游戏内 15/15 模块嵌晶玉实现零误差（按真实 6 次周一 04:00 周常刷新计：`30,534 玉 + 12 源石 + 10 单池限时券 + 12 普池基础券`，零氪限定 `72.9 抽`）。

## 2. 命令与交互设计

复用现有 `/ef`、`/zmd`、`/endfield`、`/终末地` 指令前缀，新增两条主指令，并对现有 `/ef 资源流水` 扩展按版本查询与定时归档能力。经检查，以下别名与 `plugins/endfield/catalog/commands.py` 现有指令无冲突。

### 2.1 公开版本资源与历史总览

```text
/ef 版本资源 [版本号|全部] [--含额外|--含信用|--含月签]
```

- **别名**：`版本资源`、`版本玉`、`资源统计`、`resources`。
- **默认行为**：省略版本号时展示当前最新版本（`VersionResources`）；传入 `全部` / `历史` / `all` 时展示开服至今全版本总览（`ResourceHistory`）；传入指定版本号（如 `1.7`、`1.5`）展示对应版本详情。
- **可选参数**：
  - `--含信用`：在卡片底部独立展示信用商店嵌晶玉（不改合计）。
  - `--含月签`：在卡片底部独立展示森空岛月签嵌晶玉（不改合计）。
  - `--含额外`：同时展示信用商店与森空岛月签（不改合计）。
- **权限**：公开数据，无需绑定账号，群聊与私聊均可直接查询。

### 2.2 个人攒抽估算

```text
/ef 攒抽 [账号] [目标] [零氪|小月卡|大小月卡] [--已清] [--含额外|--含信用|--含月签] [--玉 N] [--源石 N] [--特许 N] [--限时 N] [--垫抽 N]
```

- **别名**：`攒抽`、`攒抽估算`、`存抽`、`budget`。
- **账号解析**：复用现有多账号解析规则（编号、昵称、UID 后四位，默认主账号）；未绑定账号时返回 `UnboundBudget` 卡片，提示私聊发送 `/ef 绑定` 并附带当期版本三档速览。
- **目标截止点（`[目标]`）**：
  - 默认：当前版本结束日（或当前正在进行的特许寻访池结束日，具体见第 5 节默认值）。
  - 支持：`本期` / `当前池`（当期 UP 池结束，计入当期单池限时券）、`下期` / `下一池`（跨池模式 `cross_pool=True`，剔除当期单池限时券）、`本版本` / `版本末`（当期版本结束）、`YYYY-MM-DD` 自定义截止日期（需位于当前版本内）。
- **档位（`[零氪|小月卡|大小月卡]`）**：默认 `零氪`（计算口径默认包含源石配给，界面文案不带括号说明）；国服账号在近 48 小时官方流水中命中 `reason == "21"`（月卡每日领取）时，未显式指定档位可默认选用 `小月卡`（若用户显式传 `零氪` 则以用户为准）。
- **手动覆盖与降级**：
  - `--已清`：将所有“进行中待自核”活动视为已领完并折叠右栏，表头与保底收敛为确定值。
  - `--玉 N` / `--源石 N` / `--特许 N` / `--限时 N`：覆盖对应库存余额（官方流水接口不返回寻访券库存，默认按 `0` 处理；亚服默认无余额，仅展示剩余收益，传入库存参数时补充估算）。
  - `--垫抽 N`：手动指定 80 抽共享小保底已垫抽数（未传时自动读取本地抽卡分析记录）。
- **隐私边界**：群聊中 UID 脱敏为 `****XXXX`（`reveal_uid=False`），私聊中展示完整 UID（`reveal_uid=True`）。命令仅查询发送者本人绑定账号。

### 2.3 现有 `/ef 资源流水` 扩展（阶段 3）

```text
/ef 资源流水 [账号] [版本号]
```

- 支持直接按版本号（如 `1.7`）自动映射该版本起止日期，结合本地归档表查询完整版本实收流水。
- 新增国服后台 3 天定时增量归档，避免官方 90 天（嵌晶玉/源石）与 30 天（武库配额）滚动窗口导致历史记录丢失。

## 3. 数据源与零误差核算规则

### 3.1 货币换算与三类抽数定义

定义统一收口在 `plugins/endfield/rendering/resource_models.py`：

| 常量 / 指标 | 定义 |
|---|---|
| `DIAMOND_PER_PULL` | `500` 嵌晶玉 / 抽 |
| `DIAMOND_PER_ORIGINIUM` | `75` 嵌晶玉 / 源石（即 `0.15` 抽 / 源石） |
| `limited_pulls_no_ori` | `diamond / 500 + special_ticket + limited_ticket` |
| `limited_pulls_with_ori` | `(diamond + originium * 75) / 500 + special_ticket + limited_ticket` |
| `all_pool_pulls_with_ori` | `limited_pulls_with_ori + standard_ticket` |

跨池场景（`cross_pool=True`）下，`total(..., cross_pool=True)` 自动将 `limited_ticket` 清零，不计入跨池可用抽数。

### 3.2 固定周期规则（100% 派生自 AKEData）

| 项目 | AKEData 来源表 | 计算规则 |
|---|---|---|
| 日常活跃度 | `DailyActivationRewardTable` | `200 玉/天` + `2,000 通行证经验/天` |
| 周常事务 | `RewardTable`（`reward_weekly_mission_1..4`） | `500 玉/周`，按版本区间 `[start, end)` 内周一 `04:00`（北京时间）刷新次数统计（1.0 开服首周额外 `+1`），跨版本不重不漏 |
| 协议通行证（1～60 级） | `BattlePassSeasonTable` + `BattlePassLevelTable` | 零氪含源石配给固定 `600 玉 + 26 中箱 + 净 3 源石 + 6 基础券`（1.0 为 `0 基础券`，由 `levelGroupId` 自动读取） |
| 协议通行证（61+ 溢出箱） | `BattlePassTaskTable`（剔除 `catchup` 追赶组）+ `BattlePassTrackTable` | 总经验 `= (任务经验 + 天数 × 2,000) × (1 + bpExpUpRatio)`；满级需 `157,900 XP`，每 `6,500 XP` 溢出一级。零氪含源石配给加成为 `+3%`（每级 1 中箱）；协议定制加成为 `+6%`（每级 1 中箱 + 1 大箱）。中箱期望 `12.25 玉`（`20×5% + 15×35% + 10×60%`），大箱期望 `22.25 玉`（`30×5% + 25×35% + 20×60%`），按整数玉四舍五入 |
| 协议定制（大月卡增量） | `BattlePassLevelTable` + `BattlePassTrackTable` | 相对零氪增加 `+16 源石`、全部溢出大箱期望、以及 `+3%` 额外经验带来的增量中箱 |
| 小月卡增量 | `ShopMonthlyPassRewardTable` + `reward_monthlycard_immediately` | 相对零氪增加 `200 玉/天`；立得源石按 `12 源石 / 30 天` 按版本天数折算（`round(12 * days / 30)`，个人模式按剩余天数折算或按实际购买周期标注） |
| 版本问卷 | 固定规则 | 每版本 `300 玉`（1.0 额外 4 份问卷计入 1.0 冻结补丁） |
| 合计外可选周期 | `ShopGoodsTable`（`shop_spaceship_1`）与森空岛月签规则 | 信用商店 `25 玉/天`；森空岛月签按版本日期命中每月 4 / 12 / 20 日里程碑（每档累计 `260 玉/月`）统计，填入 `PeriodicRewards`，不入合计 |

### 3.3 公共数据四源增量抽取与去重边界

系统读取 AKEData `manifest.json` 全部历史版本列表，按相邻大版本做表级增量差分，保证每个奖励条目仅归属一个来源、不重不漏：

1. **AKEData 专表抽取（优先级高于 `RewardTable` 通用差分）**：
   - `FactoryManualCraftFormulaUnlockTable`：按版本新增配方解锁汇总嵌晶玉（1.0～1.7 8/8 零误差）。
   - `PrtsInvestigate`：按版本新增调查条目数 `× 200 玉`（8/8 零误差）。
   - `ShopGoodsTable × limitCount`：提取活动商店兑换嵌晶玉（剔除 `shop_spaceship_1` 信用商店）以及集成配额商店 `shop_pay_green_1`（每期特许 UP 池 `5` 张单池限时券）。
   - `DungeonTable`：按新增关卡的 `firstPassRewardId`、`rewardId`、`extraRewardId` 汇总，捕获复用奖励 ID（如 `reward_blackbox_extra_diamond=15`）与解谜关卡；所有被 `DungeonTable` 引用的奖励 ID 从通用 `RewardTable` 差分中剔除，避免重复统计或归属错位。
   - `ActivityTable` + `CheckInRewardTable` + `ActivityConditionalMultiStageTable`：提取活动签到、多阶段活动与单池 7 日签到（每期 UP 池 `5` 张单池限时券）；`ActivityWEBCommon` / `ActivityWEBFool` 等仅配置 `1 玉` 占位的网页小游戏统一按 `300 玉` 估算并标 `estimated=True`；若当前最新版本的 `activity_checkin_v1d{N}_end` 尚未热更进 `CheckInRewardTable`，自动按 `500 玉 + 2 基础券` 预估并标 `estimated=True`，热更后自动切为精确值。
2. **AKEData `RewardTable` 剩余差分（严格黑名单过滤）**：
   - 仅统计未被上述专表覆盖的剩余新增条目。
   - 强制排除以下前缀与模式，杜绝付费礼包、概览汇总、回归奖励与双计噪声：
     `originium_recharge_*`、`hint_purchase_*`、`seasonal_giftpack_*`、`newbie_giftpack_*`、`reward_giftpack_*`、`reward_payshop_*`、`payshop_*`、`reward_bp_*`、`reward_activation_*`、`reward_weekly_mission*`、`reward_happy_birthday*`、`reward_returnback_*`、`reward_ps_plus*`、`characterguide_*`、`reward_characterguide_*`、`reward_recharge*`、`reward_cash*`、`reward_monthly*`、`reward_shop_pay*`、`reward_first_pay*`、`reward_web_activity_*`、`reward_activity_skip_*`、`reward_creditshop_*`、`reward_prts_research_*`、`reward_mission_*_new`、`*overview*`。
   - 1.2 特殊规则：`reward_activity_pristine_access_v1d2*` 上限截断为 `6,000 玉`。
3. **官网公告自动解析（复用 `OfficialAnnouncementSource` / `AnnouncementStore`）**：
   - 接口：`https://web-news.hypergryph.com/api/bulletin?lang=zh-cn&code=endfield_web`。
   - 自动提取版本时间轴与名称：匹配 `「XXX」版本更新说明`，解析维护日期作为该版本 `start`、上一版本 `end`；解析正文内 `「XXX」特许寻访` 与活动开放时间窗生成 `PoolPeriod` 列表与活动状态时间窗。
   - 当前最新版本的 `end` 在下版本更新说明发布前，依次从官网前瞻/更新预告、当期最晚特许寻访结束时间推算，缺省回退 `start + 42 天`。
   - 自动抽取补偿与谢礼嵌晶玉：按 `版本更新说明 > 新版本导览/答谢 > 预告/通讯` 优先级去重，提取版本维护补偿（900 玉）、问题修复补偿（900 玉）、前瞻/导览兑换码或奖励（1,000 玉）、制作组答谢礼（3,000 玉），排除含“创作征集”“抽奖”“售票”的公告。
   - 透明边界：未上官网公告的临时热更游戏内邮件无法自动获知，卡片页脚统一保留“仅统计有官网公告的补偿邮件”。
4. **OEM 公开地图数据（`https://data.opendfieldmap.org`）**：
   - 仅用于补齐 AKEData `RewardTable` 中因复用 ID 无法通过版本差分识别的交互点（如 `delta_bot`，`20 玉/个`）。
   - **禁止**对 OEM `crate_i`（宝箱）直接做跨版本数量差值，因上游在 1.7 调整过标记分类导致历史数量回跳。
5. **1.0～1.5 冻结历史补丁（`historical_patch.json`）**：
   - 一次性静态数据文件，仅补充早期官网已下线或未入公告系统的 1.0～1.5 历史邮件补偿、1.0 开服预约/冲榜/额外问卷与特殊调整；**1.6 及以后版本不写入此文件**。

### 3.4 个人攒抽估算叠加规则

个人模式（`/ef 攒抽`）按查询时刻 `as_of`（北京时间当日）与目标截止日期 `target_end` 计算：

1. **当前库存（`stock`）**：
   - 国服角色：调用 `EndfieldOfficialClient.currency_balances()` 获取实时 `源石(1)` 与 `嵌晶玉(2)` 余额；`special_ticket` / `limited_ticket` / `standard_ticket` 官方接口无返回，默认 `0`（用户手动传参时覆盖）。
   - 亚服角色（SKPort）：默认 `stock=None`，卡片顶部展示降级提示并隐藏保底进度条；若用户显式传入 `--玉` / `--源石` 等库存参数，则按手动库存计算。
2. **确定剩余（`remaining_guaranteed`）**：
   - 剩余日常：`(target_end - today).days` 天，若森空岛 `dailyMission` 显示今日尚未领满则加计今日剩余差额。
   - 剩余周常：统计 `(as_of, target_end)` 内剩余周一 `04:00` 刷新次数，若森空岛 `weeklyMission` 显示本周未领满则加计本周剩余差额。
   - 剩余通行证：读取森空岛 `bpSystem.curLevel / maxLevel`，扣除已达等级对应的 1～60 级奖励，并按剩余天数的日常经验与未结算周期任务估算后续升级与溢出箱期望。
   - 尚未开放的活动与公告福利：开始时间晚于 `as_of` 且在 `target_end` 之前开放的活动、下期签到与未发放补偿。
   - 付费档剩余收益：若选用 `小月卡` 或 `大小月卡`，计入 `[today, target_end]` 对应剩余天数的月卡每日玉与协议定制未领部分。
3. **进行中待自核（`remaining_ongoing_unverified`）**：
   - 凡 `open_time <= as_of < end_time` 且森空岛未提供完成状态的限时活动、活动商店、干员试玩、网页活动与当期单池限时券，全部归入右栏“进行中待自核”，并附 `end_at`（`MM-DD`）提醒截止日。
   - 传 `--已清` 时 `cleared_ongoing=True`，渲染层自动折叠右栏并收敛抽数区间。
4. **双保底进度（`small_pity_pulls` / `up_pity_pulls`）**：
   - 从本地抽卡分析 `GachaService.analysis()` 读取最新 `SPECIAL`（特许寻访）统计：
     - `small_pity_pulls`：共享 80 抽小保底当前垫抽数（`small_pity_progress`）；无本地抽卡记录时为 `None`。
     - `up_pity_pulls`：仅在非跨池（`cross_pool=False`）、命中当前进行中特许 UP 池且 `large_pity_known and not large_pity_consumed` 时填入 `large_pity_progress`；若已出当期 UP、跨池估算或无记录，一律传 `None`。
   - 用户手动传 `--垫抽 N` 时覆盖 `small_pity_pulls=N`（不推断 `up_pity_pulls`，避免 80 抽小保底与 120 抽大保底在歪出常驻 6 星后错位）。
5. **大世界探索潜矿（`exploration`）**：
   - 复用 `plugins/endfield/account/exploration/service.py` 的森空岛 `domain[].levels[]` 解析结果，汇总全部已解锁地图的未收集数量，固定分为 3 列游戏内原词：`储藏箱`（`trchestCount`，全部未开储藏箱合计）、`醚质`（`puzzleCount`）、`故障机器人`（`pieceCount` 维修灵感点），与右侧汇总块组成 4 列对齐展示。
   - 以 `Exploration(items=(ExplorationItem(label, count, estimate), ...))` 按项传入未收集数量与分项预估奖励，渲染层自动汇总总预估（`Exploration.estimate`），独立展示在卡片底部，不计入顶栏抽数与保底进度。

### 3.5 新账号常驻奖励（`ResourceHistory.permanent`）

在开服至今历史总览卡中，除开服全勤累计外，额外汇总“新账号常驻奖励”，口径为开服至今所有**永不过期**的常驻一次性产出之和：

- 全部大世界常驻探索（宝箱、醚质、工业点数、维修点、塔晶、交互点）
- 地区建设等级、权限等阶、行动手册节点、工厂配方解锁、PRTS 调查
- 全部常驻主线、支线、干员密录、常驻关卡与常驻挑战首通
- 剔除全部已过期/限时活动、历史日常与周常、往期协议通行证、过期补偿邮件与往期单池限时券

## 4. 后端模块架构与后台流水归档

### 4.1 目录规划

```text
plugins/endfield/
  resources/
    __init__.py
    models.py               # 版本元信息、活动时间窗、中间明细与快照结构
    akedata_extractor.py    # AKEData 跨版本增量提取与固定周期/通行证计算
    bulletin_extractor.py   # 官网公告版本轴、卡池排期与补偿邮件提取
    oem_client.py           # OEM 公开静态数据抓取（仅 delta_bot 等稳定交互点）
    historical_patch.json   # 1.0～1.5 一次性冻结历史补丁（1.6+ 零写入）
    cache.py                # 本地 JSON 快照缓存（按 AKEData revision + 公告水位失效）
    calculator.py           # 组装 VersionResources / ResourceHistory / PersonalBudget
    service.py              # 对外查询服务（带单飞锁、冷启动降级与异步并发拉取）
    handlers.py             # /ef 版本资源、/ef 攒抽 指令入口与卡片投递
  account/
    currency/
      service.py            # 现有流水聚合（扩展版本区间解析与近 48h 月卡检测）
      archive.py            # 新增：国服流水 3 天定时增量归档任务
```

### 4.2 缓存与性能策略

- **公共版本快照缓存**：落盘于 `data/endfield/resource_snapshot.json`，缓存键为 `(akedata_manifest_revision, latest_bulletin_cid, oem_channel_revision)`。命中缓存时 `/ef 版本资源` 为毫秒级纯内存读取，不触发上游网络请求；AKEData 发新版本或公告更新时后台单飞刷新。
- **个人查询并发拉取**：`/ef 攒抽` 并发拉取（`asyncio.gather`）：公共快照、森空岛 `card_detail()`、国服 `currency_balances()` 与本地 `gacha_service.analysis()`。单源超时或失败按字段优雅降级（如流水接口超时则 `stock=None` 退化为剩余收益模式，不导致整卡报错）。

### 4.3 国服流水 3 天后台定时归档（阶段 3）

- **复用现有表结构**：直接复用 `plugins/endfield/account/store.py` 既有的 `currency_logs` 与 `sync_states` 表，使用 `stream_key = "currency:1" | "currency:2" | "currency:3"` 记录同步水位与失败退避，不新增数据库表。
- **调度注册**：在 `plugins/endfield/handlers.py` 的 `timer.add_job` 注册后台任务 `endfield_currency_archive`（每 6 小时巡检一次，筛选距离上次成功同步超过 72 小时的国服角色，单角色间隔 1.5～3 秒低频串行拉取）。
- **静默降级**：自动跳过亚服与 SKPort 角色；凭证失效或上游限流时记录 `sync_states` 错误与指数退避（最长 7 天），绝不向用户主动推送报错消息。

## 5. 前后端展示契约核对

前端渲染代码位于 `plugins/endfield/rendering/resource_models.py` 与 `plugins/endfield/rendering/resources.py`（契约单测位于 `tests/test_endfield_resource_cards.py`，当前在独立分支 `feat/endfield-resource-stats` 上 3/3 全部通过）。

### 5.1 接口与字段逐项映射

| 模型 / 入口 | 字段 / 参数 | 后端提供方与契约约束 | 状态 |
|---|---|---|---|
| `draw_resource_cards` | `view, *, reveal_uid=False, include_periodic=False` | 群聊传 `reveal_uid=False`，私聊传 `True`；命中 `--含额外/--含信用/--含月签` 时传 `include_periodic=True` | 已对齐 |
| `PeriodicRewards` | `credit_shop_diamond`, `skland_signin_diamond` | 默认不展示且始终不入合计；用户仅选 `--含信用` 时将 `skland_signin_diamond` 置 `0` 即可单独展示（`rows()` 自动过滤零值） | 已对齐 |
| `Reward` | `label`, `note`, `source`, `end_at`, `estimated`, `for_target_pool` + 5 项资源 | `estimated=True` 或 `source="estimated"` 时自动附加 `· 预估`；同组内来源严格互斥，防止重复入账 | 已对齐 |
| `VersionResources` | `version`, `name`, `start`, `end`, `fixed`, `activities`, `paid_extras`, `pools`, `as_of`, `extra_periodic` | `fixed` 与 `activities` 互斥且求和等于零氪（含源石配给）；**历史版本传 `as_of=None`**，仅当期版本传今日日期 | 已对齐 |
| `VersionResources.paid_extras` | `tuple[Reward, ...]` | `resources.py:307` 对每项独立执行 `total((baseline, item))`，故 `小月卡` 传相对零氪增量，**`大小月卡` 必须传 `小月卡 + 协议定制` 相对零氪的合计增量** | 已核对（需后端严格遵守） |
| `PoolPeriod` | `name`, `start`, `end`, `cumulative` | `cumulative` 为该版本开服截至 `period.end` 的零氪累计可获资源；当期版本 `as_of` 自动渲染等宽状态标签（`已结束`/`进行中`/`未开放`） | 已对齐 |
| `ResourceHistory` | `versions`, `current_version`, `permanent` | `versions` 按版本升序；`current_version` 高亮对应柱与明细行；`permanent` 传常驻一次性总产出 | 已对齐 |
| `PersonalBudget` | `version`, `nickname`, `server`, `uid`, `target`, `remaining_guaranteed`, `remaining_ongoing_unverified`, `stock`, `stock_source`, `small_pity_pulls`, `up_pity_pulls`, `tier`, `detail_unavailable`, `cleared_ongoing`, `cross_pool`, `exploration`, `extra_periodic` | 余额未知传 `stock=None`（区别于 `Resources()` 零余额）；`stock_source` 取 `"official"` / `"manual"` / `"mixed"` / `None`；`up_pity_pulls` 在已消耗或跨池时传 `None`；跨池时保留当前池 `limited_ticket` 可自动触发提示且从合计剔除 | 已对齐 |
| `Exploration` / `ExplorationItem` | `items: tuple[ExplorationItem, ...]`（含 `label`, `count`, `estimate: Resources`） | 按项传入未收集数量与分项预估奖励，总预估由 `Exploration.estimate` 自动汇总，不计入抽数与保底 | 已对齐 |
| `UnboundBudget` | `public: VersionResources \| None` | 未绑定用户传入当期 `VersionResources`，自动展示绑定引导错误块与当期三档速览 | 已对齐 |

### 5.2 契约核对与已落地的口径约定

1. **手动传库存时的卡片来源标识（已由渲染层补齐）**：
   - `PersonalBudget.stock_source` 支持 `Literal["official", "manual", "mixed"] | None = None`（默认 `None`，有库存时兼容按 `"official"` 处理）。
   - `"manual"`（亚服或纯手动输入）：表头保持 `SKLAND`，顶部状态行提示“本次估算使用手动输入的库存。”，页脚标明 `手动输入库存`，保底进度条正常计算。
   - `"mixed"`（国服官方余额叠加手动补充券/玉）：表头保留 `OFFICIAL`，页脚注明 `官方资源流水 · 手动补充库存`。
2. **跨池模式下明细分组小计的展示口径（`resources.py:121`）**：
   - `_group()` 标题右侧小计调用 `total(items)`（未传 `cross_pool`），而顶栏总计与保底条使用 `total(..., cross_pool=view.cross_pool)`。
   - 约定：后端在 `cross_pool=True` 时，当前池的单池限时券若仍有未领部分，可保留在明细项中（以触发渲染层内置的“当前池限时券无法跨池使用。”提示），同时在 `note` 标注“仅限当期池”，避免用户误解分组小计与顶栏抽数之差。
3. **小月卡版本源石的折算方式**：
   - 30 天小月卡立得 12 源石，面对 42～43 天版本存在两种行业习惯：按版本天数折算（`round(12 * days / 30)`，如 43 天折 `17 颗`）或按单张整数计（`12 颗`）。设计暂按**按版本天数比例折算**（与社区按天口径一致），并在小月卡明细中注明天数基准。

## 6. 分阶段实施与验证计划

| 阶段 | 交付内容 | 验收标准 |
|---|---|---|
| 阶段 0（已完成） | 前端 3 个渲染文件迁移至独立分支 `feat/endfield-resource-stats`（基于 `main`），编写设计文档与契约核对 | `pytest tests/test_endfield_resource_cards.py` 全部通过，主工作区 `feat/skland-auto-signin` 零污染 |
| 阶段 1 | 实现 `plugins/endfield/resources/` 公共核算引擎（AKEData + 官网公告 + OEM + 1.0～1.5 冻结补丁 + 快照缓存）并接入 `/ef 版本资源` | 离线回归单测通过：1.0～1.7 衍质源石 8/8 版本零误差（共 326 颗），1.7 嵌晶玉 15/15 模块零误差（`30,534 玉`，含 6 周周常），无新增手工版本表 |
| 阶段 2 | 实现个人攒抽估算器（森空岛 + 国服余额 + 抽卡保底 + 探索潜矿）并接入 `/ef 攒抽` | 覆盖国服正常、`--已清`、跨池、亚服降级、未绑定与 `--含额外` 全路径单测，并通过实卡出图目检 |
| 阶段 3 | 实现国服流水 3 天后台定时归档（`endfield_currency_archive`）与 `/ef 资源流水 <版本号>`，补齐 `/help` 与更新日志，将 `docs/index.md` 状态改为 `现行` | 归档幂等、退避与亚服跳过单测通过；全仓测试通过 |
