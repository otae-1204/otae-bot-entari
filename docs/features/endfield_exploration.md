# 终末地地区探索查询

更新日期：2026-11-27（Asia/Shanghai）。

## 使用方式

先私聊 `/ef 绑定` 添加游戏账号，再发送：

```text
/ef 探索
/ef 探索 2
/ef 探索 昵称
/ef 地区探索 UID后四位
/ef 账号 探索 2
```

`/zmd`、`/ef`、`/endfield`、`/终末地` 共用现有入口。子命令支持 `探索`、`地区探索`、`探索统计`、`explore` 和 `exploration`。省略账号时使用当前用户的主账号；未设主账号时沿用账号存储层的首个账号回退。编号、昵称及 UID 后四位的解析也复用现有规则。

一次查询展示所选账号返回的全部大地区和小地区。“全部地区”以森空岛实际返回的数据为准，未公开、未解锁或尚未同步的内容无法补推。命令只查询发送者自己的绑定账号。群聊中 UID 脱敏，私聊中显示所选账号的完整 UID。

## 图片预览

下图使用截图中可见的 13 个地区作为本地样例，已标注“非实时查询”，不代表任何账号的当前进度。

![地区探索收集进度](../images/endfield-exploration/exploration.png)

未完成、未知总量和异常数量的展示见[边界数据预览](../images/endfield-exploration/partial.png)（线上的 `domain_N` 与英文名、未收录大区的默认色条）。

## 数据与字段

复用 `EndfieldOfficialClient.card_detail()`：

```text
GET /api/v1/game/endfield/card/detail?roleId=<角色>&serverId=<区服>
data.detail.domain[]
  domainId / name
  levels[]
    levelId / name
    <收集字段>: {count, total}
  collections[]
    levelId
    <收集字段>: 已收集数
```

接口鉴权、签名刷新和服务地址选择由现有客户端处理。每次查询获取一次当前档案，不按地区逐条请求，不硬编码地区名或地图数量。`levels[]` 提供名称、已收集数和总量；`collections[]` 仅在对应已收集字段缺失时，按 `levelId` 补充数量，不补造总量。

六列固定按用户指定顺序排列：

| 列 | API 字段 | 显示名称 |
| --- | --- | --- |
| 1 | `trchestCount` | 储藏箱 |
| 2 | `puzzleCount` | 醚质 |
| 3 | `blackboxCount` | 工业点数 |
| 4 | `pieceCount` | 维修灵感点 |
| 5 | `equipTrchestCount` | 装备模板箱 |
| 6 | `trstarCount` | 塔晶 |

既有响应结构见 [森空岛 UI 数据清单](../reference/skland_endfield_ui_data_inventory.md#49-地区建设与探索-domain)。其中早期文档只记录了前五类字段。第六类 `trstarCount` 的结构另与公开适配器的 [EndfieldDetail 类型定义](https://github.com/wahaha216/koishi-plugin-skland/blob/b25b595abd3d7dd74b1d7e8f22fb89b78e33c81a/src/types/endfieldDetail.ts)交叉核对；该链接是第三方适配器源码，并非森空岛官方接口文档。列名及顺序按本次用户提供的森空岛截图和说明确定，没有复制该适配器的实现。

数据边界：

- 大数字为已收集数，小数字为总量。`0/N` 表示尚未收集；只有总量明确为 0，且已收集数为 0 或未提供时，显示 `—`。
- 字段缺失显示 `?`。例如只有已收集数时显示 `5/?`，不会把缺失字段当作没有这种收集物，也不会写成已完成。
- 非负整数及对应数字字符串可解析；负数、布尔值、非整数和异常结构保留为未知。
- 已收集数大于总量时保留原值并标注 `!`，不截断数值或改成 100%。
- 接口按旧地图在前、新地图在后返回大地区（`domain`），出图时整体倒序，最新的大地区排在最上面；各大地区内的小地区（`level`）沿用接口顺序。同一大地区内重复的非空 `levelId` 保留首条并提示；不同大地区允许出现相同 `levelId`。
- 接口的 `name` 常为英文（如 `Valley IV`、`The Hub`、`Test Area`）或与 ID 相同（如 `indie_dg007`）。本地素材清单已收录的小地区按 `levelId` 改用清单里的中文名（`indie_dg007` → 首墩内部、`indie_dg016` → 遂明、`map02_lv005` → 试验园区）；大地区用所属地图的中文名，`domain_1` / `domain_2` 分别对应清单的 `map01`（四号谷地）/ `map02`（武陵），其他 ID 则取其已收录小地区共同所属的地图。清单未收录的新地区保留接口原文，不硬编码名单。
- 只存在于 `collections[]` 的小地区仍会展示，名称缺失时用 `levelId` 标识，总量显示未知。空的大地区保留提示，不从结果中静默删除。
- 档案更新时间取 `base.saveTime`，按北京时间显示，写在页脚右侧。`currentTs` 是请求时刻，不用于冒充游戏同步时间；缺失时页脚改写大区数。

## 实现位置与渲染

| 文件 | 职责 |
| --- | --- |
| `plugins/endfield/account/exploration/models.py` | 六列定义、进度状态和地区视图模型 |
| `plugins/endfield/account/exploration/service.py` | 纯数据解析，处理缺失、兼容字段、重复区域和更新时间 |
| `plugins/endfield/rendering/exploration.py` | 卡片文档（Afterglow）、合计与收集度、分页、缩略图拼接与图标 |
| `plugins/endfield/account/exploration/thumbnails.py` | 公开地图名称／ID 匹配、图块选择与缺图降级 |
| `plugins/endfield/account/exploration/artwork.py` | 森空岛原始图标的本地读取与内嵌 |
| `plugins/endfield/account/exploration/version.py` | 读取游戏版本标签，失败时返回未知 |
| `plugins/endfield/account/regions.py` | 大地区主题色，与基建卡片共用 |
| `assets/image/endfield/exploration/` | 立体地区图标、六类列头图标、来源清单 |
| `plugins/endfield/catalog/commands.py` | 子命令、别名及文字帮助 |
| `plugins/endfield/handlers.py` | 当前用户账号选择、取数、图片缓存及发送 |
| `scripts/help_pages.json` | 帮助卡片中的探索入口 |
| `scripts/render/render_endfield_exploration_preview.py` | 定稿同数据、线上分类与边界样例出图，可读脱敏详情文件 |

视图解析只读取本地素材清单，不访问网络、不注册机器人事件。命令复用 `_card_detail_with_snapshot()` 和角色任务锁，因此同角色并发请求及接口失败沿用账号查询现有处理。该调用也沿用已有的持有率快照更新行为，没有新增探索数据库。

出图通过 Afterglow（render-server）完成，按终末地卡片规范 v0.4 与开发机离线定稿 `/home/otae/style_audit/out/restyle_B/B_exploration_r4`（不纳入仓库）还原，1280 逻辑宽、1.5 倍缩放（成品宽 1920 px）：

- 表头包含小标 `ENDFIELD / SKLAND`、标题“地区探索”、副标题“昵称 · 区服 · UID · 游戏版本 V1.2”（没有的项省略）与水印 `EXPLORE`；右侧显示“总体收集度”与 56 px 百分数，分页时为“本页收集度”。百分数只统计每格都已知且不超量的地区，向下取整；无可统计地区时显示 `--`。
- “探索总览”面板包含六格统计块（图标、类别名、已收集合计与弱色总量，千分位）。只累加数量与总量都已知、且不超量的格子；有格子未计入时数值后加 `?N` 小标签；整列没有此类收集物时显示“—”，一格都无法累加时显示 `--`。
- “地区明细”面板为每个大区设置一条浅灰标题栏，左侧为地区色竖条（`regions.region_theme_color` 按 ID / 名称取色，与 #1b2228 按 68% 混合，与基建卡相同；未收录大区使用默认黄色）、大区名和“N 个地区”，右侧为六列列名与图标；其下每个地区占一行圆角行，隔行使用 `--block` 底色，依次展示 56 px 缩略图、名称（最多两行）与六格“已收集 / 总量”。未收满为蓝色，缺失显示弱色 `?`，超量为红色并带 `!`，无此类收集物显示“—”。空的大区显示一行“暂无地区明细”。
- 面板下方的状态行在出现 `?`、`!` 时说明其含义；服务层的其他解析提示各占一行（超量提示与 `!` 说明重复，不再单列）。
- 页脚左侧显示“数据来源 森空岛”；右侧分页时为“2 / 3”，不分页时为“档案更新 …”，没有存档时间时为“共 N 个大区”。

每页最多 24 行地区明细，空的大地区占一行；超过时继续分页，保留全部行，每页的每个大区段都以标题栏开头，统计块、收集度与地区数都只计本页。缩略图在 Pillow 里拼好并缩到 50 px 显示尺寸后内联，收集物图标同样预先压成黑色剪影，渲染时不访问图片地址、不写临时文件。

每次命令先确认账号并读取当前数据，再使用 `_render_account_pages()` 缓存图片。缓存键包含卡片渲染版本、账号、区服、群聊／私聊状态和视图内容摘要；数量或版本标签变化后重新绘图，群聊不会复用包含完整 UID 的私聊图片。

## 地区缩略图

每个小地区名称前优先展示森空岛同款立体图标。资源来自官方新版[地区探索组件](https://assets.skland.com/_static_assets/game-tools/RegionExploreTable-D36RE3Dz.js)：多数 PNG 以内嵌 Base64 保存，雪松林和遂明使用独立图片地址。组件共映射 17 个区域，首墩与首墩内部共用一张图。六类列头图标也从同一组件提取，并按其表头与统计字段逐列核对。

原始图片已存入 `assets/image/endfield/exploration/`。`manifest.json` 记录来源、地区映射和 SHA-256；地区名称及所属关系由[森空岛公开地图树](https://zonai.skland.com/web/v1/game/endfield/map/tree)补充。已收录区域无需联网下载素材，渲染时直接内嵌本地 PNG。具体来源和维护方式见[素材说明](../../assets/image/endfield/exploration/README.md)。

匹配先确认大地区，再查找其下的小地区。大地区依次按精确 ID、`domain_1` → `map01` / `domain_2` → `map02` 别名、完整名称查找；小地区优先使用精确 ID，找不到 ID 时按完整名称匹配；重名或跨地区的候选不猜测。本地立体图标另外允许只凭 `levelId` 命中：素材清单中只出现一次的 `levelId` 即使大地区不匹配也能取图，结果仍按接口返回的大地区 ID 和 `levelId` 归位。素材请求只访问公开地图树、索引及图片地址，不携带账号凭据、UID 或收集统计。

未收录的新区域尝试平面地图回退，图块由 [AKEData 素材索引](https://data.akedata.wiki/asset-sync-index.json)提供。选取 `levelmapchunks` 下的低分辨率 `l_` 资源，优先使用 `sprites`，缺少完整矩形网格时尝试 `textures`。两类资源独立校验，不混合拼接；每个区域最多使用 64 块。图块按横向坐标和自下而上的纵向坐标排列，整张网格等比缩放到名称前的方框中。回退只处理缺少立体图标的区域，保留已有官方图标。

公开地图树和素材索引的缓存有效期设为 1 小时；图块复用共享素材通道的缓存与下载预算。索引缺失、地区未匹配或下载缺图时显示占位，名称和六列统计仍正常展示。元数据请求失败或图片下载不全时，渲染健康检查会阻止该图片进入完整结果缓存，使下次查询能够重试。

## 单元测试与样例预览

在项目根目录运行：

```bash
.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_endfield_exploration.py tests/test_endfield_exploration_card.py
.venv/bin/python scripts/render/render_endfield_exploration_preview.py   # 需 render-server
```

新增测试覆盖命令别名、主账号和指定账号、群聊脱敏、完整命令分发、单次档案请求、接口错误、未绑定与无效账号、六列对应关系、新地区、缺失／零值／异常计数、旧字段按 ID 合并、重复区域、大地区倒序与组内原序、北京时间、分页完整性和图片缓存隔离。卡片测试（`test_endfield_exploration_card.py`）覆盖文档内容、合计与收集度、格子配色、地区色条、说明行、分页页码、缩略图拼接与缺图降级。另用 `domain_1` / `domain_2`、英文或裸 ID 名称和真实 `levelId` 模拟线上响应，验证中文名、主题色和离线立体图标。版本测试另覆盖标签提取、查询失败、冷请求不早于 HTTP 超时被截断，以及版本变化后重新出图。

缩略图测试另覆盖大地区和小地区的精确匹配、`domain_N` 别名、重名歧义、图块坐标、两类素材选择、不完整网格、路径限制、名称前的图片布局，以及元数据异常、缺图和渲染健康状态。官方图标的测试验证原始文件哈希、六列表头、13 个参考区域的离线匹配、仅凭 `levelId` 命中，以及新增区域回退时保留已有立体图标。

预览脚本将 `plugins/endfield` 作为独立包加载，不读取绑定凭据、不启动机器人。`mockup` 用定稿同一份数据（`tests/fixtures/endfield/exploration/screenshot.json`，截图可见的 13 个地区，标注“截图示例（非实时查询）”）；`real-categories` 模拟线上响应（`domain_N`、英文名、未收录大区、未收满 / 缺失 / 超量、存档时间）；其余为单个地区、0%、缺图、长名字、缺可选数据、空数据、AKEData 分块回退和分页样例。输出在 `output/exploration-card/`。`--file` 可再出一张脱敏详情文件的图（昵称替换、UID 省略）。

帮助图片更新方式：

```powershell
.\.venv\Scripts\python.exe scripts/render/render_help_cards.py --page endfield --output-dir data/endfield/exploration/previews/help --write
```

## 本次验证与待验收项

2026-11-27 改用 Afterglow 出图：定稿同数据出图 2560 × 3383（定稿 2560 × 3384），以下 2026-10-07 的记录针对旧版 HTML 卡。

2026-10-07，Windows / Python 3.13：截图样例的 13 个地区均成功匹配并加载官方立体图标，六类收集物图标在收集概况中展示一次，版本标签为 `V1.5`。逻辑尺寸为 1210 × 1696.56 px，PNG 尺寸为 1513 × 2120 px（样式定稿后在 Linux / Python 3.12 预览环境重新采样）。分页压力样例保留 73 行，分为 24、24、24、1 行。新增的 `mixed` 样例在截图数据上散布 4 处未收齐和 1 处缺失总量。8 张探索样例均无文字溢出、无破图，导出 HTML 打开时没有外部请求。布局记录保存在 `data/endfield/exploration/previews/validation.json`。

探索测试共 38 项，其中 15 项覆盖图标。上述相关回归结果为 **314 passed、116 subtests passed**，有一条第三方 `creart` 事件循环弃用警告；完整输出保存在 `data/endfield/exploration/validation/tests.txt`。探索模块、测试和预览脚本的 Ruff 检查、格式检查，以及 `git diff --check` 均通过。终末地帮助卡片已重新生成，尺寸为 1325 × 1147 px，通过布局与产物一致性检查。

提交前另执行了全量测试，结果为 **1983 passed、21 failed、2 skipped、460 subtests passed**。在同一 Python 环境、未修改的上游 `f6d1716` 独立工作区中，21 项失败全部复现：1 项 B 站文档图片像素比对、1 项 Grok 响应字节数断言、3 项 HTTP 代理测试，以及 16 项 Windows SQLite 临时文件清理测试。该环境的 httpx 版本为 0.24.0，代理测试涉及较新版本的参数和内部结构。此 PR 不修改这些模块；完整结果和基线复现分别保存在本地 `full-tests.txt`、`baseline-failures.txt`，与上述回归报告同目录。

本机绑定表为空，因此本次未验证实际账号的最新接口响应或 QQ 投递。部署后需要用已绑定账号执行 `/ef 探索`，核对全部地区名称、六类计数与森空岛当前页面是否一致，并确认群聊、私聊和指定账号的图片发送。亚服沿用现有客户端路径，但本次没有亚服真实响应样本，不能将离线测试视为该区服的线上验收。
