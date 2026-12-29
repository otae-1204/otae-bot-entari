# 终末地“档案库收集检查”功能指南

本模块已在生产环境启用。本文档面向维护者，记录数据链路、口径决策与已验证或未验证的边界，避免重复排障。

## 功能概览

| 命令 | action | 说明 |
|---|---|---|
| `/ef 档案`（别名 档案库/报告/report/reports） | `archive_view` | 档案库三页签总数 + 分类统计 + 本版本新增清单（图片卡） |
| `/ef 档案 刷新` | `archive_refresh` | 重新抓取 AKEData 全量数据与上一游戏版本基线并落盘，随后返回统计卡 |
| `/ef 档案 收集 [账号]`（别名 进度/progress） | `archive_progress` | 个人“已获得 docNum / 全库总数”进度卡（需绑定森空岛账号） |

本模块设计与蚀刻章模块（`docs/features/endfield_medal_guide.md`）对齐：通过 AKEData 全量快照对比上一版本
基线计算版本新增，采用自动刷新 + JSON 双槽快照缓存，并保留手动刷新。两者的**关键差异**在于森空岛对档案只提供
`card/detail → data.detail.base.docNum` 一个总数（无逐条明细，见
`docs/reference/skland_endfield_ui_data_inventory.md` §11），因此**没有**“缺什么”明细查询，
个人侧只有“已获得/总数/缺 N 条”。

## 按需刷新（档案与蚀刻章共用）

- 查询奖章统计、缺章、档案统计或档案收集进度时调用公共刷新器；启动和空闲时不检查，
  没有后台轮询。个人查询先确认已绑定账号，避免无效查询触发同步。
- AKEData 只在游戏发布新包或热更时变化，检测只取最新 manifest（几 KB JSON，按分钟带 `?t=` 绕过缓存直取）。
  成功检查全机器人共享 **1 分钟**冷却，跨用户、群和上述命令共用；锁内再次检查，
  同时到来的查询只发起一轮请求。超过冷却也需等下一次查询才检查，无人查询就没有请求。
- 每次检查等待一次 manifest 刷新，不使用缓存中的旧清单判断“没有变化”；数据表拉取仅在
  版本指纹变化时发生。
- 检查时间、结果、修订和连续失败次数保存在 `data/endfield/collection_refresh.json`，
  重启沿用冷却。旧版状态（schema 1）会被忽略，升级后第一次查询重新检查。
  首次查询或缺少快照时自动初始化；触发更新的查询等待本轮结束后读取快照。
- 指纹包含 latest 完整版本条目（热更号、表路径、发布时间）、上一游戏版本条目、
  `sharedRevision` 和 `updatedAt`。包括相同版本号下的发布元数据更新，指纹变化才拉取数据表；
  取消每 6 小时强制重新拉取数据表。若上游修改数据表且未更新 manifest，需手动强制刷新。
- 一轮固定使用同一份 manifest，档案与蚀刻章共享中文文本表的请求缓存标识。
  本轮仅抓取首次初始化、缺少成功指纹或修订变化的快照。
- 检查或任一快照更新不完整时保留连续失败次数，下一次查询从 **1 分钟**起、每次翻倍、
  最长 **30 分钟**后重试；一次完整成功后清零。每个用户不会各重试一次，重启也沿用
  失败冷却。已成功的快照不重复拉取数据表；失败时查询继续使用旧快照，首次初始化失败则提示
  稍后查询或手动刷新。
- `/ef 档案 刷新`、`/ef 奖章 刷新` 绕过冷却并强制重新抓取对应快照，与按需更新共用锁，
  成功后记录检查状态；另一项仍未跟上时，下一次查询立即补查。
  只同步公开配置，玩家进度仍由原个人查询流程获取。
- 基线失败时先更新可用总数，仅保留与目标上一版本 ID 一致的基线，其余清空；
  不记录成功指纹，等待重试。当前表为空或校验不完整时保留旧快照。
- `current`、`baseline`、修订指纹通过临时文件原子替换一起保存；保存失败保留旧值。
  检查状态写盘失败时本进程仍保留冷却，但重启后可能提前检查。
- “本版本新增”仍比较**上一游戏大版本**，不会把同一大版本的前一次热更当作基线。

AKEData 的 `publishedAt` 是站点数据发布时间，不是下一次游戏热更的预告。游戏在维护窗口
发布新包，站点随后更新 manifest；查询驱动的 1 分钟检查会在发布后第一次到期的查询发现
新修订，无需等一整天。可手动提前刷新。

相关实现位于 `plugins/endfield/catalog/refresh.py`（成功检查冷却、修订检测与失败退避）、
`catalog/snapshot_store.py`（原子持久化）与 `handlers.py`（查询及手动入口）。
回归测试位于 `tests/test_endfield_collection_refresh.py`。

## 数据链路（2026-09-10 实测 1.5.3）

### 2026-09-24 计数口径修正

玩家只能获得以下每组任务评价档案的一个版本，因此 `_1` / `_2` / `_3` 每组按一份
收集档案计数（不按名称全局去重）：

- `nar_sm1l1m4_hatman_*` 对应“哈特曼记录·其一”。
- `nar_sm1l1m5_hatman_*` 对应“哈特曼记录·其二”。
- `nar_sm1l1m5_Alexander_*` 对应“亚历山大记录·其一”。
- `nar_sm1l1m5_Hans_*` 对应“老汉斯记录·其一”。

仅匹配上述 12 个明确 ID。展示优先选 `_1`，缺失时选已有版本；计数与版本对比统一
使用 `_1` 作为收集 ID。新快照、旧磁盘快照读取、个人进度和版本新增均使用相同口径，
旧快照无需手动删除或重新下载。基线中的其他版本 ID 同样归一化，避免换版误报新增。

AKEData `1.5.3@10506507-7` 实测：原始 509 → 可收集 **501**，电子档案 96 → **88**；
见闻辑录 **399**、音像存档 **26**、中枢档案 **76**。规范化后的 501 个 ID 与本次抓取
的 Open Endfield Map 已部署档案目录一致。

以下 2026-09-10 的 495 等数字是旧构建的原始条目数，不是修正后的可收集上限。

AKEData 档案库表结构如下（`https://data.akedata.wiki/<tableCfgPath>/`，Referer 必须为
`https://cf.akedata.top/`）：

```text
PrtsPage (3)          三大页签：document=中枢档案 / multi_media=音像存档 / text=见闻辑录
  └─ PrtsCategory (6) 子分类：document=中枢档案59 / report=调查报告16 / media=多媒体26
                      / paper=纸质记录276 / digital=电子档案93 / collection=藏品25
      └─ PrtsFirstLv (447 组，含 3 个空组)  firstLvId → categoryId + itemIds[]
          └─ PrtsAllItem (495 条，nar_* id)  firstLvId + type + name(text-id) + order
```

在**页签归属链（核心口径决策）**上，`PrtsAllItem.type` 与 `PrtsPage.pageType` 一一对应
（document/multi_media/text），实测 495 条全部可归属、无混合类型组、无孤儿条目。
因此：

- **有效范围为 PrtsAllItem 中 type 出现在 PrtsPage 的条目**（当前 495 条），包含
  中枢档案 75（中枢档案 59 + 调查报告 16）、见闻辑录 394（纸质记录 276 + 电子档案
  93 + 藏品 25）、音像存档 26（多媒体 26）。
- AKEData 站点上的“任务文本”“地图文本”两个 tab 是由 `DialogTextTable` /
  `LevelDescTable` 合成的**虚拟分类**，其内容不在 PrtsAllItem 内——实现上不抓取这两张
  表即可自然排除（用户确认口径：中枢档案、见闻辑录、音像存档计入有效范围，任务与地图文本不计入）。
- `PrtsReading`（补充阅读，21 组）的 `prtsId` 引用**不在** PrtsAllItem 中（实测 0/3
  命中），不属于本口径，已排除。

条目名称均为 `{id: int, text: ""}` 形式的 text-id（含负数 int），需查询 `I18nTextTable_CN`
（~18MB，与奖章共用 `akedata` namespace 的 HTTP 磁盘缓存，同版本仅拉取一次）。

## 版本新增 diff

- 调用 `pick_previous_game_version()`（manifest `versions[]` 跳过 latest 及同 major.minor
  revision）后抓取对应版本的 `PrtsAllItem`（历史版本恒定，HTTP 缓存 TTL 7 天），提取 nar_id 集合作为
  baseline（只存 id 黑名单，`data/endfield/archive_snapshot.json` 的 `baseline` 槽）。
- 新增条目为 current 快照中 id 不在 baseline 的条目。实测 **id 跨版本稳定**，1.4.4（462 条）
  → 1.5.3（495 条）重叠 100%，新增 33、删除 0。
- 快照完整度校验在构建条目数 < 表条目数 80% 时拒绝落盘（`_MIN_AKEDATA_ARCHIVE_COMPLETENESS`，
  防止 manifest 先于表文件可见时抓取残缺数据覆盖有效快照）。

## docNum 口径（未完全验证，维护者注意）

森空岛 `card/detail → data.detail.base.docNum` 是玩家已获得档案数（单人数字，无明细）。
进度卡使用 `missing = 去除互斥版本后的快照总数 − docNum`，`docNum > 总数` 时显示口径异常提示而非负数。

2026-09-10 的**旧记录更正**为 docNum=472 与截图中已收集数量 372 + 26 + 74 一致，
但截图未证明全库上限为 495；此前据原始表计数推断 missing=23 不成立。全库分母现按
上面的互斥版本规则修正，森空岛返回的玩家已收集数量保持原值。

## 代码地图

| 职责 | 文件 |
|---|---|
| 抓取 | `plugins/endfield/providers/akedata.py`：`fetch_akedata_archive_tables` / `fetch_akedata_prts_all_item` |
| 模型 | `plugins/endfield/catalog/models.py`：`ArchiveItemView/SnapshotView/BaselineView/DiffView/ProgressView` |
| 视图构建 | `plugins/endfield/catalog/views/archives.py`：`build_akedata_archive_snapshot`（纯函数） |
| 存储 | `plugins/endfield/archives/store.py`：`ArchiveSnapshotStore`（current+baseline 双槽） |
| 编排 | `plugins/endfield/catalog/service.py`：`fetch_archive_snapshot_akedata` / `fetch_archive_baseline` / `build_archive_diff` / `build_archive_progress_view` |
| 命令 | `plugins/endfield/catalog/commands.py`：`ARCHIVE_ALIASES`（注意英文 `archive` 已被挑战历史占用，不可用作别名） |
| 处理 | `plugins/endfield/archives/handlers.py`：`_handle_archive`（F1）/`_handle_archive_progress`（F2，由 `plugins/endfield/handlers.py` 分发并复用个人命令路径） |
| 渲染 | `plugins/endfield/rendering/archive_stats.py` 渲染统计卡（Afterglow，预览上限 `PREVIEW_LIMIT`；`cards.draw_archive_stats_card` 转调）；`archive_progress.py` 渲染个人进度卡（Afterglow；`cards.draw_archive_progress_card` 转调）；`archive_common.py` 提供页签布局、页签图标与概览三格（两张卡共用） |
| 单测 | `tests/test_endfield_archive.py`（无网络，含分类采样与预览选取）；`tests/test_endfield_archive_stats_card.py`（统计卡文档内容、并排分节、图片内联、缺图降级）；`tests/test_endfield_archive_progress_card.py`（进度卡文档内容、完成率取整与封顶、口径异常提示、页签图标） |
| 检查脚本 | `scripts/endfield/inspect_endfield_archive.py`（在线拉取表结构/计数/版本 diff，缓存在 `output/endfield-archive-inspect/`） |
| 预览脚本 | `scripts/render/render_endfield_archive_preview.py`（读取缓存表，获取公开图标，输出统计卡与使用演示数字的个人进度卡；不修改运行快照）；`scripts/render/render_endfield_archive_stats_preview.py`、`render_endfield_archive_progress_preview.py`（两张卡的离线预览：定稿同数据 mockup 与边界用例）。三个脚本均将 `plugins/endfield` 作为独立包加载（不执行其 `__init__`，不打开凭据库），经 render-server 出图 |

## 渲染备注

- 卡头突出**档案总数 + 本版本新增**；分类区按游戏入口顺序：见闻辑录（纸质记录、
  电子档案、藏品）→ 音像存档（多媒体）→ 中枢档案（中枢档案、调查报告）。截图里的
  玩家已收集数量不作为全库配置总数；1.5 本地样本全库为 495 条。
- 新增档案用**大物品 Icon + 一次名称**展示，不重复组名，不添加描述或获取条件。
  物品图来源为 `PrtsFirstLv.icon`，CDN 使用 `sprites/prts/icon/<icon>.png`；入口图
  使用 `sprites/prts/<PrtsPage.icon>.png`。路径与本地 `v3-archive.js` 的 `assetUrl`
  规则一致，最终预览所用图标已加载验证。入口白色素材在浅底上用 CSS 调深。
- **统计卡已改用 Afterglow 出图**（`rendering/archive_stats.py`，1280 逻辑宽、1.5 倍缩放，开发机离线定稿
  `/home/otae/style_audit/out/restyle_A/A_archive_stats_real_r2.png` 不纳入仓库，设计规范 v0.4），采用标准表头（小标
  `ENDFIELD / AKEDATA`，副标题“游戏版本 X · 相较 Y 版本”，水印 `ARCHIVE`），右侧并排展示“档案总数”与
  “本版本新增”（黄色），中间 1px 竖线；无基线时只显示总数、副标题只写游戏版本。页签概览面板三格；
  “新增档案”面板按页签分节，物品格为浅灰渐变底 + 物品图（按定稿的取景缩放并带投影，Pillow 预合成后
  内联）+ 名称，同一行的格等高、名称留在图下。页脚左侧为“数据来源 AKEData”、右侧为“档案组 N”。
  档案名中的游戏行内标记（如 `nar_digital_map02_13003_1` 的 `<@nar.mark>■■</>`）与零宽空格在渲染时去除。
- `PREVIEW_LIMIT = 24` 控制整张图的新增预览上限；按分类轮流选取再恢复
  游戏顺序，尽量保留小分类。**完整 diff、全库数量和新增总数不受截取影响**，面板末尾
  注明新增总数、预览数与未展示数。设为 0 可关闭预览。预算分配后，被截取且至少
  展示一行的页签向下对齐整行；重新按子分类选取以保留小分类。完整页签和不足一行
  的小预览不裁减。上限无需用满：1.6 样本为见闻 18 + 音像 1 + 中枢 4 = 23 条。
  裁减后若有剩余预算，优先补齐其他页签的短行；1.2 样本可展示见闻 12 + 音像 6 +
  中枢 6 = 24 条。
- 网格列数常量为 `GRID_COLUMNS = 6`，≥ 6 条的页签占满一行、6 列图格；不足 6 条的页签占 `max(2, 条数)` 列，
  宽度足够时与前一节并排（中间一条竖线），否则另起一行。预览设有上限，统计卡固定输出单张图片，不再分页；
  只获取预览范围内的物品图。缺图时图格显示“暂无图像”。
- **个人进度卡已改用 Afterglow 出图**（`rendering/archive_progress.py`，1280 逻辑宽、2 倍缩放，开发机离线定稿
  `/home/otae/style_audit/out/restyle_A/A_archive_progress_real_r3.png` 不纳入仓库），采用标准表头（小标 `ENDFIELD / SKLAND`，副标题
  “昵称 · 区服 · UID”，水印 `ARCHIVE`），右侧“完成率”56px 百分数（向下取整，只有收齐才是 100%，超过总数封顶）。
  第一块面板是已获得 / 全库总数 / 尚缺统计块与“收集进度”深灰进度条（右侧“已获得 / 总数”）；第二块是
  “全库分类”小节（右侧全库条数）与页签概览三格，标签本身说明是全库数量。页脚左侧为数据来源、右侧为快照版本；
  docNum 超过快照总数时页脚追加“森空岛档案数超过快照总数，进度仅供参考”。内容量固定，始终输出单张图片。

![档案收集进度卡片预览](../images/endfield-medals/archive-progress.png)
- 旧快照不含 `icon_url` 时，执行 `/ef 档案 刷新` 更新一次即可补齐图标。
- 调整版式时递增 `CARD_RENDER_VERSION`（统计卡切换为 Afterglow 时为 `endfield-card-v66`，进度卡为 `v67`）。
- 复现当前预览可运行 `.venv\Scripts\python.exe scripts/render/render_endfield_archive_preview.py`。
  脚本默认读取 1.6 / 1.5 缓存表；可通过 `--current` / `--previous` 指定其他已有缓存版本。
