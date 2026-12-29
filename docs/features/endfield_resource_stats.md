# 终末地资源统计与攒抽估算

现行 · 2026-12-29 · 北京时间

## 1. 选择查询方式

| 要查的内容 | 示例 | 如何读结果 |
|---|---|---|
| 版本全勤奖励 | `/ef 版本资源 1.7` | 比较零氪、小月卡和大小月卡三档。通行证溢出箱、网页活动和未公布的末签按预估值计算。 |
| 开服累计和新号常驻奖励 | `/ef 版本资源 全部` | 新账号常驻奖励已计入开服累计，两行不能相加。 |
| 新账号常驻资源分布 | `/ef 版本资源 常驻` | 按来源查看嵌晶玉、衍质源石和普池券。普池栏包含新手池专用券，不能全部用于普通寻访。 |
| 自己还能攒多少抽 | `/ef 攒抽 本期` | 看“确定剩余”和“进行中待自核”两栏。森空岛没有常规活动的领取状态，已领完时加 `--已清`。 |
| 国服账号实际收支 | `/ef 流水 2 1.6 嵌晶玉 获取` | 查看 2 号账号在 1.6 版本内获得的嵌晶玉。流水只统计已记录的变动。 |

## 2. 查询参数

下列指令也可以用 `/zmd`、`/endfield` 或 `/终末地` 开头。个人查询只读取发送者绑定的角色。

### 2.1 公开版本资源与历史总览

```text
/ef 版本资源 [版本号|全部] [零氪|小月卡|大小月卡] [--含额外|--含信用|--含月签]
/ef 版本资源 常驻
```

- **别名**：`版本资源`、`版本玉`、`资源统计`、`resources`。
- 省略版本号查看当期奖励，指定版本号查看对应版本。`全部`、`历史` 和 `all` 都可查看开服至今的总览。使用 `常驻` 查看新账号可获得的一次性奖励。
- 默认按零氪计算。发送 `/ef 版本资源 全部 大小月卡`，开服累计、柱状图与逐版本明细都会按大小月卡计算，新账号常驻奖励保持不变。`常驻` 不接受档位参数。
- 发送 `/ef 版本资源 1.7 小月卡`，表头、对比表高亮行、资源分布、奖励明细和卡池累计均按小月卡计算。选择大小月卡时，小月卡与协议定制分列。每个卡池累计从版本开始算到该池截止，月卡按经过天数折算，协议定制购买奖励只计一次。
- 单版本和常驻卡各有三张环形图，每张图的占比以该项资源的总量为分母。特许券和限时券看下方明细。常驻奖励不含信用商店和月签。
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
  - 默认算到当前版本结束。未公布下一池排期时，使用 `版本末` 或版本内的具体日期。
  - 支持：`本期` / `当前池`（当期 UP 池结束，计入当期单池限时券）、`下期` / `下一池`（跨池模式 `cross_pool=True`，剔除当期单池限时券）、`本版本` / `版本末`（当期版本结束）、`YYYY-MM-DD` 自定义截止日期（需位于当前版本内）。
- **档位（`[零氪|小月卡|大小月卡]`）**：默认 `零氪`（计算口径默认包含源石配给，界面文案不带括号说明）；国服账号在近 48 小时官方流水中命中 `reason == "21"`（月卡每日领取）时，未显式指定档位可默认选用 `小月卡`（若用户显式传 `零氪` 则以用户为准）。
- **手动覆盖与降级**：
  - `--已清`：将所有“进行中待自核”活动视为已领完并折叠右栏，表头与保底收敛为确定值。
  - `--玉 N` / `--源石 N` / `--特许 N` / `--限时 N`：覆盖对应库存余额（官方流水接口不返回寻访券库存，默认按 `0` 处理；亚服默认无余额，仅展示剩余收益，传入库存参数时补充估算）。
  - `--垫抽 N`：手动指定 80 抽共享小保底已垫抽数（未传时自动读取本地抽卡分析记录）。
- **隐私边界**：群聊中 UID 脱敏为 `****XXXX`（`reveal_uid=False`），私聊中展示完整 UID（`reveal_uid=True`）。命令仅查询发送者本人绑定账号。

### 2.3 国服资源流水

```text
/ef 资源流水 [账号] [版本号|日期|开始日期 结束日期|-d 天数|-a] [--资源 币种] [--类型 获取|消耗]
```

- 账号可填编号、昵称或 UID 后四位。绑定多个角色且未指定时，按提示选择角色。
- 省略时间范围查近一个月。用 `/ef 流水 1.7` 按版本查，或用 `/ef 流水 2026-11-25 2026-12-23` 查指定日期。版本号、日期、`-d` 和 `-a` 只能选一种。
- 流水按北京时间自然日归属。起始日和结束日都计入，版本查询截至下次更新日前一天，当前版本截至今日。日常和周常的游戏内刷新时间另按 04:00 计算。
- `--资源` 可选源石、嵌晶玉、武库配额，支持用逗号分隔多项。省略 `--类型` 时同时统计获取和消耗。群聊中的 UID 只显示后四位。
- 官方接口仅保留源石和嵌晶玉近 90 天、武库配额近 30 天的记录。用 `-a` 查看已保存的全部流水。超过保留期或接口暂不可用时，版本查询会注明“仅本地归档”。首次归档前已经过期的记录无法补回。

## 3. 核对资源口径

### 3.1 货币换算与三类抽数定义

普池基础券只计入全池合计。

| 常量 / 指标 | 定义 |
|---|---|
| `DIAMOND_PER_PULL` | `500` 嵌晶玉 / 抽 |
| `DIAMOND_PER_ORIGINIUM` | `75` 嵌晶玉 / 源石（即 `0.15` 抽 / 源石） |
| `limited_pulls_no_ori` | `diamond / 500 + special_ticket + limited_ticket` |
| `limited_pulls_with_ori` | `(diamond + originium * 75) / 500 + special_ticket + limited_ticket` |
| `all_pool_pulls_with_ori` | `limited_pulls_with_ori + standard_ticket` |

跨池估算剔除当前池的限时券，只计入目标池自身在截止日前可获得的限时券。信用商店、森空岛月签和个人探索预估不计入合计或保底。

### 3.2 周期奖励与估算假设

| 项目 | AKEData 来源表 | 计算规则 |
|---|---|---|
| 日常活跃度 | `DailyActivationRewardTable` | `200 玉/天` + `2,000 通行证经验/天` |
| 周常事务 | `RewardTable`与 `ActivityWeeklyTaskMileStoneTable` | 第 2、4、6、8 分档共 `500 玉/周`，第 10 分档无玉。按版本区间 `[start, end)` 内周一 `04:00`（北京时间）刷新次数统计（1.0 开服首周额外 `+1`），跨版本不重不漏 |
| 协议通行证（1～60 级） | `BattlePassSeasonTable` + `BattlePassLevelTable` | 零氪含源石配给固定 `600 玉 + 26 中箱 + 净 3 源石 + 6 基础券`（1.0 为 `0 基础券`，由 `levelGroupId` 自动读取） |
| 协议通行证（61+ 溢出箱） | `BattlePassTaskTable`（剔除 `catchup` 追赶组）+ `BattlePassTrackTable` | 总经验 `= (任务经验 + 天数 × 2,000) × (1 + 经验加成比例) + 购买附赠经验`。满级需 `157,900 XP`，每 `6,500 XP` 溢出一级。零氪含源石配给加成为 `+3%`（每级 1 中箱）；协议定制加成为 `+6%`（每级 1 中箱 + 1 大箱）。中箱期望 `12.25 玉`（`20×5% + 15×35% + 10×60%`），大箱期望 `22.25 玉`（`30×5% + 25×35% + 20×60%`），合并箱子期望后按 `round` 取整 |
| 协议定制（大月卡增量） | `BattlePassConst` → `CashShopGoodsTable` → `RewardTable`，另查等级与经验加成表 | 公开“大小月卡”档按每期购买一次计算。1.0～1.7 每期购买立得 20 颗源石，等级奖励共 16 颗，合计比小月卡多 36 颗。购买附赠的经验按商品标注值计入等级与溢出箱估算。 |
| 小月卡增量 | `ShopMonthlyPassRewardTable` + `reward_monthlycard_immediately` | 相对零氪增加 `200 玉/天`；立得源石按 `12 源石 / 30 天` 按版本天数折算（`round(12 * days / 30)`，个人模式按剩余天数折算或按实际购买周期标注） |
| 版本问卷 | 固定规则 | 每版本 `300 玉`（1.0 额外 4 份问卷计入 1.0 冻结补丁） |
| 合计外可选周期 | `ShopGoodsTable`（`shop_spaceship_1`）与森空岛月签规则 | 信用商店 `25 玉/天`；森空岛月签按版本日期命中每月 4 / 12 / 20 日里程碑（分别为 80、80、100 玉）统计，填入 `PeriodicRewards`，不入合计 |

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
   - 下个版本的更新说明尚未发布时，优先核对官网维护预告，再核对当期活动或寻访排期。两者都缺失时按 42 天估算。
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
   - 付费档剩余收益：若选用 `小月卡` 或 `大小月卡`，计入 `[today, target_end]` 对应剩余天数的月卡每日玉与协议定制未领部分。个人攒抽以当前库存和等级为准，不再加算协议定制购买时发放的源石和经验。
3. **进行中待自核（`remaining_ongoing_unverified`）**：
   - 凡 `open_time <= as_of < end_time` 且森空岛未提供完成状态的限时活动、活动商店、干员试玩、网页活动与当期单池限时券，全部归入右栏“进行中待自核”，并附 `end_at`（`MM-DD`）提醒截止日。
   - 传 `--已清` 时 `cleared_ongoing=True`，渲染层自动折叠右栏并收敛抽数区间。
4. **双保底进度（`small_pity_pulls` / `up_pity_pulls`）**：
   - 从本地抽卡分析 `GachaService.analysis()` 读取最新 `SPECIAL`（特许寻访）统计：
     - `small_pity_pulls`：共享 80 抽小保底当前垫抽数（`small_pity_progress`）；无本地抽卡记录时为 `None`。
     - `up_pity_pulls`：仅在非跨池（`cross_pool=False`）、命中当前进行中特许 UP 池且 `large_pity_known and not large_pity_consumed` 时填入 `large_pity_progress`；若已出当期 UP、跨池、目标日期晚于闭池时间或无记录，一律传 `None`。
   - 账号有库存且没有当期 UP 池，或估算目标跨池时，“120 抽新池大保底”从 0 抽起算。80 抽小保底沿用已有垫抽。未取得库存时不显示保底条。
   - 用户手动传 `--垫抽 N` 时覆盖 `small_pity_pulls=N`（不推断 `up_pity_pulls`，避免 80 抽小保底与 120 抽大保底在歪出常驻 6 星后错位）。
5. **大世界探索潜矿（`exploration`）**：
   - 复用 `plugins/endfield/account/exploration/service.py` 的森空岛 `domain[].levels[]` 解析结果，汇总全部已解锁地图的未收集数量，固定分为 3 列游戏内原词：`储藏箱`（`trchestCount`，全部未开储藏箱合计）、`醚质`（`puzzleCount`）、`故障机器人`（`pieceCount` 维修灵感点），与右侧汇总块组成 4 列对齐展示。
   - 以 `Exploration(items=(ExplorationItem(label, count, estimate), ...))` 按项传入未收集数量与分项预估奖励，渲染层自动汇总总预估（`Exploration.estimate`），独立展示在卡片底部，不计入顶栏抽数与保底进度。

### 3.5 新账号常驻奖励（`ResourceHistory.permanent`）

核对“新账号常驻奖励”时，只保留开服累计中不会过期的一次性产出。

- 全部大世界常驻探索（宝箱、醚质、工业点数、维修点、塔晶、交互点）
- 地区建设等级、权限等阶、行动手册节点、工厂配方解锁、PRTS 调查
- 全部常驻主线、支线、干员密录、常驻关卡与常驻挑战首通
- 剔除全部已过期/限时活动、历史日常与周常、往期协议通行证、过期补偿邮件与往期单池限时券

## 4. 归档与核验

后台每 6 小时巡检一次国服绑定角色。每种货币首次归档拉取官方仍保留的全部流水，之后距成功同步满 72 小时再增量拉取。手动查询成功也会更新归档时间。亚服和 SKPort 角色跳过归档。

发现流水缺失时，先查 `/ef 流水 -a`，再按币种核对官方保留期限。若凭据过期，私聊重新绑定后手动查询一次。后台遇到限流或凭据错误时会延长重试间隔，最长 7 天，不主动发消息。维护时应保留 `data/endfield/endfield.db`，删除数据库会丢失已超出官方期限的历史记录。

版本资源首次查询可能需要下载多期数据。读取上游失败时保留已有快照。若公开版本数字与预期不符，先核对维护时间、活动开放区间和限购次数，再检查同一奖励是否同时被专表和通用表计入。1.0～1.5 的历史补录仅用于已下线的早期奖励，后续版本应修正取数规则。

在仓库根目录运行以下离线测试。测试使用临时数据库，无需绑定真实角色。

```bash
python -m pytest -q tests/test_endfield_currency_archive.py tests/test_endfield_resources_engine.py tests/test_endfield_budget.py tests/test_endfield_resource_cards.py
```

修改帮助页后，按[帮助图片生成指南](../development/help_cards.md)重新生成终末地帮助卡，并运行 `python scripts/render/render_help_cards.py --check`。
