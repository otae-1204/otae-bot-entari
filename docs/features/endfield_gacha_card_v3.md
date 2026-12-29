# 终末地抽卡分析图 v3 与消息投递

`/ef 抽卡` 分析图采用 Afterglow 文档，宽 1920 逻辑 px（1.5 倍缩放，成品宽 2880 px；离线定稿位于开发机
`/home/otae/style_audit/out/restyle_C/gacha_v3/after_r12.png`，不纳入仓库）。有重构记录时排为三栏，重构寻访（+ 其他寻访）作为较窄的侧栏
（默认居右，依次为特许寻访 | 武器申领 | 重构寻访），没有重构记录时折叠为两栏（特许寻访 + 其他寻访 | 武器申领）；
上方总览为总数格 + 每栏一格。记录**不折叠**，每个池（包括全部历史池）、每条记录（六星、信物与申领赠礼、免费十连）均完整列出；
长度只靠分页控制，单页不超过 4096 逻辑 px。超过 3 张图时以 QQ 合并转发发送。

## 代码位置

| 位置 | 作用 |
| --- | --- |
| `plugins/endfield/gacha/draw.py` | 版面模型（纯函数）：分栏与排序、保底格、记录行（`GachaRow`）、池头文字、总览格、分页（`paginate_gacha`） |
| `plugins/endfield/rendering/gacha_analysis.py` | Afterglow 文档：表头、总览、栏、池卡片、出货行；按版面常量算每块高度（`build_measure`）；立绘与图标在 Pillow 里裁切、淡出、缩到显示尺寸后内联 |
| `plugins/endfield/rendering/cards.py` `draw_gacha_analysis_cards` | 入口与回滚开关：默认 v3；`gacha_layout: v1` 走旧版两栏（`_draw_gacha_analysis_cards_v1`，Playwright）；v3 出图服务不可用或拒绝文档时也回退 v1 |
| `plugins/endfield/handlers.py` `_finish_gacha_pngs` | 抽卡投递：≤3 张普通消息，>3 张合并转发，逐级回退 |
| `plugins/endfield/handlers.py` `_send_forward_pngs` | 合并转发；失败时逐张发普通图片消息，返回 `satori` / `images` |
| `scripts/render/render_endfield_gacha_preview.py` | 合成账号预览（见文末） |

## 版式（定稿 after_r12）

- 画布采用 1920 宽。规范 §2 只把 1920 列给丰碑 / 回响，抽卡分析按已定稿的 1920 实现；旧版是 1600。表头按 1920 / 1280 = 1.5 等比放大
  （§5），小标 OFFICIAL、水印 HEADHUNT，右上显示“同步正常 / 部分数据 / 统计已补齐”描边标签与同步时间。
- 栏宽在三栏下按 1 : 1 : 0.86 分配（639 / 639 / 550 px），两栏各 922 px；栏标题下设 2px 深线，没有栏底板；每个池一张白卡
  （12 圆角、1px 浅边）。
- 池头在角色池左侧放置半幅立绘（宽 max(40%, 250px)，`center 12%` 裁切，向右淡出），武器池左侧放置 88px 小图标（两个 UP 并排）；
  名称上方显示“● CURRENT”小字；右侧显示总数 / 付费 · 免费 / 垫抽。特许、重构组的副标题不再写池类型（栏标题已写），
  也不再写“x 个付费六星”。
- 保底格每格展示标签、数值和一行说明；固定的规则说明（“特许间共享继承”“第 4 次十连必出六星”等）不再重复，
  有信息量的补充在同一行（软保底、含继承、未用）。加急招募在格内与记录行中均写为“免费十连”。
- 出货行高度一律为 54，包含 44px 图标、名称（单行，超出省略）与“第 n 抽 · 日期”、深灰条（5px 圆角，最短 76px 包裹文字），
  当前累计使用黄色；未命中当期 UP 的记录在名称后加实心红“歪”，小保底 / 大保底不再标注；赠礼行使用浅黄底且不画条。
  免费十连单独一行，上方一条虚线，右侧显示“免费十连”小标签。
- 页脚左侧显示数据来源，右侧显示“免费十连单列展示，不计入任何保底”，多页时接“ · 2 / 3”。

## 分栏与排序

后端只给出 `kind_key`、`series_key`、`series_index`、`is_current`、`latest_ts` 等字段（不排序、不分栏），
栏位完全由 `draw.py` 的 `GACHA_LAYOUTS` 决定（`build_gacha_columns` 按“有没有重构池”和
`gacha_rerun_side` 选一种）：

| 排法 | 栏（从左到右） |
| --- | --- |
| `right`（默认） | 特许寻访 \| 武器申领 \| **重构寻访 + 其他寻访**（侧栏，0.86 宽） |
| `left` | **重构寻访 + 其他寻访**（侧栏） \| 特许寻访 \| 武器申领 |
| 无重构池（两种设置相同） | 特许寻访 + 其他寻访 \| 武器申领（等宽，不留空列） |

| 栏 | 分组 | kind_key |
| --- | --- | --- |
| 特许寻访 | 上：特许寻访（池头不写类型） | `special` |
| | 下（仅两栏）：“其他寻访 · 各池独立保底” | `joint` `standard` `beginner` `unknown_char` |
| 重构寻访 | 上：重构寻访 | `rerun` |
| | 下：“其他寻访 · 各池独立保底” | `joint` `standard` `beginner` `unknown_char` |
| 武器申领 | — | `weapon_limited` `weapon_rerun` `weapon_constant` `unknown_weapon` |

- 默认排法 `right` 将特许、武器两个主栏固定在左侧同一位置，是否存在重构记录只决定右侧是否增加一栏；阅读顺序保持
  “先看常规主力池，再看重构”。`left` 适用于需要将重构放在视线起点的场合。
- 无重构时“其他寻访”接在特许寻访下方，两者同属角色池，与 v1 的“角色 | 武器”两栏一致；
  放进武器栏会把角色池和武器池混排。点绘申领（`weapon_rerun`）属于武器栏，不会触发重构栏。
- 总览格顺序跟随栏序（`right` 下为总数 | 特许 | 武器 | 重构）；两栏时不显示重构寻访格。

- **当期卡**（`FEATURED_KINDS` = 特许、重构、限时申领、点绘申领，且 `is_current`）排在最前，带 CURRENT 标签、
  “当前累计”行和保底格；按 kind 顺序（限时 → 点绘）。
- 其余按 `(系列最近抽取时间, series_key, series_index, latest_ts)` 倒序，同一系列的各期始终相邻、新期在前。
  复刻无论是同 poolId 再开放（`pool_version` 不同）还是换新 poolId，`series_key` 相同，因此版面一致；
  多期系列的卡片副标题写“第 n 期”，历史期写“累计已继承至第 m 期”。
- 其他寻访、常驻申领即使是该类最新一期也按历史池样式展示（垫抽数仍在池头右侧）。
- `kind_key` 为空（旧夹具）时交由注册表 `resolve_pool_kind` 识别，前端不写名称子串判断。
- 当基础寻访开关 `GachaAnalysis.show_standard_pools`（配置 `plugins.endfield.gacha_show_standard`，
  默认展示）为假时不出卡片，“其他寻访”组末尾留一行虚线说明
  “基础寻访已按设置隐藏：N 抽 · M 个六星，仍计入总数与角色寻访”；分组标题的统计只计算可见池；
  只剩基础寻访时分组标题与说明照样保留。总览数字不变。

## 卡片

池头展示名称（多期系列取系列名）、副标题（类型 · 第 n 期 · 最近日期 · 继承说明 · 统计补齐 · 同步失败），
右侧显示“总数 / 付费 · 免费 / 垫抽”。名称与副标题超出宽度时换行（行数按字体度量预先算出，池头随之增高）。
角色池横幅从 `characterportrait`（全身立绘，人物位置各不相同）裁取半身：单 UP 池的官方页签（`tabImage`）是该立绘的头像裁切，
在缩小后的立绘中匹配命中即以该处为头部中心裁切（宽 = 页签宽 × 2.8，框比例 86:80）；联合池页签为拼图、或匹配未命中时按常规位置裁切。
立绘未获取到时不放横幅，不使用头像图标裁切（头像为单独绘制的大头构图，裁为横幅后画面残缺）。裁好的 `banner_bust_v2_*` 在有效期内直接复用，不再重复获取立绘。
出图时再按池头大小裁切、淡出并合成到卡片白底上（JPEG），联合池只展示第一位 UP。

保底格（仅当期卡展示）：

| kind | 格 | 数据来源 |
| --- | --- | --- |
| `special` | 距小保底（特许间共享继承，进软保底时加注）· 距大保底（120）· 距下次信物（240） | `small_pity_*`、`large_pity_*`、`keepsake_progress/claims` |
| `rerun`（2×2） | 距六星保底（全部重构共享继承）· 距大保底（120，本期首个当期 UP）· 距下次免费十连（即加急招募：系列累计 x/30·60·90，已获 n/3，未用 k）· 距下次信物（系列累计，含继承 y 抽） | 另读 `rush_*`、`series_total`、`series_inherited_total` |
| `weapon_limited` | 距小保底（x 次十连）· 距大保底（80） | 首个 UP 已出时显示“已触发 · 第 N 抽获得 UP” |
| `weapon_rerun`（2×2） | 距小保底 · 距大保底 · 距武库赠礼 · 距点绘赠礼（系列累计申领次数，含继承） | `next_rewards`、`series_claims`、`series_inherited_claims` |

字段缺失时显示“--” / “无” / “待识别”，不会报错。

记录行（`GachaRow`，键 `<card_key>:<序号>`）按当前累计 → 六星与赠礼（池内位置新→旧）→ 免费十连（含加急招募）→ 空态排列。
赠礼文案由 `(kind_key, gift_kind)` 决定：信物显示“第 240 抽赠送信物”（重构按系列累计写“累计第 N 抽”）、
点绘申领的 UP 武器显示“点绘赠礼”、武库箱显示“武库赠礼”、其他武器池显示“UP武器”。
加急招募行主行写“免费十连 · 角色名 / 未出六星”，副行写“日期 · 累计 60 抽获得 · 不计保底”。

## 分页（按版面模型装箱）

1. **高度计算**由 `rendering/gacha_analysis.build_measure` 直接从版面常量算出每块高度——出货行 54、免费十连 68.5（加 10 下边距）、
   保底格每行 79.5、池头至少 96（名称 / 副标题换行按 HarmonyOS 字体度量预先算出）、栏头、分组标题、提示块、表头与总览；
   文档中的盒子即按这些尺寸绘制，预测页高与实际出图一致（预览脚本逐页核对）。不再启动浏览器测量。
2. **单页判定**满足“首页开销 + 最高一栏 ≤ 4096 − 16”时输出 1 页（上限取 `GACHA_PAGE_MAX_HEIGHT`）。
3. **按栏装箱**时，第 p 页栏高上限为 `min(L + (p>0 ? 首页开销−续页开销 : 0), 可用高度)`；整栏可容纳即作为末页，
   否则底部预留“续见第 n 页”。池卡片只在两行之间拆分（≥4 行才拆、每段 ≥2 行），续段采用“（续）”池头
   （“接第 n−1 页 · 第 a–b / 总 条”，浅灰底）；分组标题不单独留在页末；续页从“其他寻访”中间开始时先补“其他寻访（续）”；
   已显示完的栏显示“本栏已在第 k 页展示完毕”。
4. **页数与栏高均衡步骤**先以最宽松的 L 得到最少页数 N，再二分求能装进 N 页的最小 L（约 12 次装箱，毫秒级）。
5. **并发出图阶段**为每页生成一份文档，将各页同时交由 render-server 渲染。出图服务不可用或拒绝文档时回退到 v1 两栏并记录日志。

第 2 页起没有总览，标题为“昵称 · 抽卡分析（续）”，页脚右侧显示“· n / N”。

## 投递

| 页数 | 发送方式 |
| --- | --- |
| ≤ 3 | 与其他命令相同：一条消息里放全部图片 |
| > 3 | 一条 QQ 合并转发，每个节点 1 张图，节点名“终末地抽卡分析”，头像为 bot 自身；超过 50 个节点拆成多条 |

回退链与日志（`[endfield-gacha]`）：

1. 首选 Satori `<message forward>`，记录日志 `deliver mode=forward via=satori pages= bytes= elapsed=`。
2. 抛出异常或无 session 时，该段每页单独发送一条普通图片消息，顺序不变；记录日志 `satori forward element failed, sending N pages as images …` 与 `via=images`。
3. 逐张发送也失败时，剩余页按每条 ≤3 张分批发送，第一条附带一句说明；记录日志 `merged forward unavailable, fallback=batches …` 与 `mode=batches`。

影拓 / 回响历史超过 >2 页时采用合并转发，转发失败时同样逐张发送图片；逐张发送也失败时回复文字提示分页查看。

## 配置与回滚

配置在 `entari.yml` 的 `plugins.endfield` 段（`plugins/endfield/config.py`）。

| 配置 | 默认 | 作用 |
| --- | --- | --- |
| `gacha_layout` | `v3` | `v1` 回到旧版两栏（1280 宽、6144 上限、按行数预算分页） |
| `gacha_rerun_side` | `right` | 重构侧栏位置：`right` = 特许 \| 武器 \| 重构，`left` = 重构 \| 特许 \| 武器；无法识别时按 `right` 并记 warning。没有重构记录时两种设置都是两栏 |
| `gacha_forward_above` | `3` | 超过几张改为合并转发；`0` 关闭合并转发（一律普通消息） |
| `gacha_show_standard` | `true` | `false` 隐藏基础寻访卡片（仍计入总数） |

## 新增池类型

1. 后端在 `plugins/endfield/gacha/pools.py` 注册新的 `PoolKind`（规则参数、识别前缀 / 枚举、`sort_rank`）。
2. 前端将对应的 `kind_key` 加入 `draw.py` 的某个 `*_SECTION`（`GACHA_LAYOUTS` 的三种排法共用这些分组）。
   漏加时导入 `draw.py` 会直接断言失败（`tests/test_endfield_gacha_layout.py` 也会覆盖）。
3. 如需当期卡（CURRENT、当前累计行、保底格），加入 `FEATURED_KINDS`，并在 `build_pity_cells` 编写保底格模板。
4. 赠礼文案不同则补充 `gift_label`；更新本文的分栏表与保底格表；通过预览脚本添加一个样本确认版面。

## 预览与校验

```bash
.venv/bin/python scripts/render/render_endfield_gacha_preview.py [--cases mockup heavy ...]
```

预览脚本不读取凭据、不联网、不打开数据库（插件包按独立包加载），合成账号的记录按固定种子生成，图片使用 AKEData 真图
（`--art-dir`，默认 `output/gacha-analysis-real-art`）。样例包含定稿同数据（mockup）、线上全部池类型、无重构两栏、
重构栏在左、只有一个卡池、重度账号（分页）、超长名称、缺图、新号、隐藏基础寻访、部分同步失败 + 小黑盒补齐、没有记录。
每页 PNG、预测页高、请求体大小与出图耗时写入 `output/gacha-analysis-card/validation.json`。

相关测试包括 `tests/test_endfield_gacha_layout.py`（两种排法与两栏折叠、排序、保底格、记录行、分页纯函数与高度上限）、
`tests/test_endfield_gacha_analysis_card.py`（文档内容、按版面算出的页高、分页页码、烘焙图片、入口与 v1 回退）、
`tests/test_endfield_challenge.py::EndfieldGachaDeliveryTests`（投递与回退、节点拆分、影拓规则不变）。
