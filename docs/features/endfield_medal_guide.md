# 终末地 · 蚀刻章/奖章模块（贡献说明）

> 面向 otae-bot-entari 维护者。本模块新增两张卡片：**F1 蚀刻章统计**（版本对比 + 新增详情）与 **F2 个人缺章**（未获得 / 未升满 / 未镀层）。

---

## 1. 功能

| 卡片 | 命令 | 内容 |
|---|---|---|
| **F1 蚀刻章统计** | `/zmd 奖章` | 蚀刻章总数 + 三级（金/银/灰）分布 + 相较上一游戏版本的新增奖章详情（双列） |
| **F2 个人缺章** | `/zmd 奖章 缺章` | 玩家未获得 / 未升满 / 未镀层；未升满显示“当前档 → 升级后”左右双卡（各带图标 + 描述 + 条件）；页头右侧展示本人**奖章墙**（名片展示位的 10 枚） |

**F1、F2 均通过 Afterglow 出图**（设计规范 v0.4，共用部件在 `rendering/medal_common.py`：古铜强调色、统计格、奖章块、分页、取图与缩放）。

- **F1**（`rendering/medal_stats.py`，定稿 `style_audit/out/restyle_A/A_medal_stats_real_r3.png`）采用标准表头（小标 `ENDFIELD / AKEDATA`，副标题“版本 X”，水印 `MEDALS`，底线 7px 蚀刻章古铜 `#b39a5e`）；统计面板两行（总数 + 金/银/铁三档 / 可镀层·可升级·本版本新增）；“新增蚀刻章”面板在 ≥6 枚时按两列等宽、同行等高排布，每格 88px 章图 + 名称、分类与标签（“可镀层”古铜浅底）、描述、条件；页脚写“数据来源 AKEData”，分页时右侧写“1 / 3”。
- **F2**（`rendering/medal_missing.py`，定稿 `style_audit/out/restyle_A/A_medal_missing_real_r5.png`）表头包含小标 `ENDFIELD / SKLAND`、副标题“昵称 · 服务器 · UID”、古铜底线与 `MEDALS` 水印；有奖章墙时右侧是十格蜂窝，左侧副标题下设三枚计数小块（未获得 / 未升满 / 未镀层，4px 色条，为 0 时弱化），无墙或续页时采用紧凑表头。统计面板单行展示已拥有 / 总数 + 6px 进度细条，金 / 银 / 铁三档。下方按未获得（两列）、未升满、未镀层各设一块面板；后两组每枚是“当前档位 → 升级后”/“镀层前 → 镀层后”左右两卡夹一个灰色三角。条目已按小节分组，不加逐条分类色条。页脚左侧显示 `进度：森空岛 SDK · 元数据：AKEData`，右侧显示“快照版本 X · 已展示 N”，分页时再加“1 / 3”。

游戏文案里的 `<image=…>` 等行内标记在构建快照与读取快照时清除（线上“洗尽浊蓝”条件曾露出原始标记）；文案里的换行（`white-space: pre-wrap`）按行分开排。每条显示 **描述**（17px）+ **获取条件**（15px 弱色），分别取自 AKEData 的 `completeDesc` 与 `conditions`，不显示 Lv 标签，也不加“获取条件”“镀层条件”前缀。

---

## 2. 数据源

- **AKEData**（游戏客户端 TableCfg，CDN 稳定）提供 `AchievementTable` + `AchievementTypeTable` + `I18nTextTable_CN`。奖章名称 / 描述 / 条件 / 分类名都是 text-id，经 `i18n` 表解析。
- **森空岛 SDK**（玩家进度）取自 `card/detail` 的 `achieve.achieveMedals[]`，需账号绑定。只携带 `level` / `isPlated` / `initLevel` / 各档图标 URL，**不含描述与条件**（这两者来自 AKEData）。
- **森空岛 SDK**（奖章墙）取自同一响应的 `achieve.display`，是**展示位槽位 → hex id** 的映射（`{"1": "<hex>", …, "10": "<hex>"}`），指向 `achieveMedals[].achievementData.id`。这是玩家在游戏名片上自选的 10 枚，与“缺章”无关，仅作 F2 页头装饰：
  - **映射值为真实 id 而非图片**，hex = `md5(achv_id)`，因此可直接关联 AKEData 奖章记录（实测 10/10 命中），实现“展示奖章统计”不需要任何图像识别；通过 `build_medal_id_index` 还原。
  - **槽位序号即蜂窝坐标**，奇数为上排、偶数为下排，同列两格是相邻的一对（1/2、3/4 …），不是“前 5 后 5”。

> 取数细节见 `docs/reference/akedata_data_access_guide.md`；森空岛字段见 `docs/reference/skland_endfield_personal_api.md`。

公开快照与档案共用按需刷新：查询统计或缺章时触发，启动和空闲时不轮询。
AKEData 只在游戏发布新版本或热更时变化，检测只取最新 manifest（几 KB JSON，按分钟带 `?t=` 绕过缓存直取），
成功检查全机器人共享 **1 分钟**冷却，失败后从 **1 分钟**起指数退避、最长 **30 分钟**
由查询触发重试。完整构建、热更号或发布元数据变化才拉表，不再每 6 小时强制校验大表。
并发查询合并，检查状态落盘、重启沿用冷却；失败或表尚未就绪时保留旧快照。
手动 `/zmd 奖章 刷新` 绕过冷却强制刷新，与按需更新共用锁。
基线始终使用上一游戏大版本，热更不会重置“本版本新增”。具体失败处理和实现见
[档案指南的按需刷新说明](endfield_archive_guide.md#按需刷新档案与蚀刻章共用)。

---

## 3. 架构（文件分工）

| 文件 | 职责 |
|---|---|
| `plugins/endfield/providers/akedata.py` | `fetch_akedata_medal_tables` / `fetch_akedata_achievement_table`（历史基线） / `fetch_akedata_baseline` |
| `plugins/endfield/catalog/service.py` | `build_akedata_medal_snapshot`（聚合全量） / `build_medal_diff`（F1） / `build_medal_missing_view`（F2，含奖章墙） / `_i18n_text` / `_tier_text` |
| `plugins/endfield/catalog/models.py` | `MedalItemView` / `MedalSnapshotView` / `MedalDiffView` / `MedalMissingView` / `MedalWallItemView` / `MedalProgressView` / `MedalBaselineView` |
| `plugins/endfield/catalog/views/medals.py` | `parse_player_medal_wall`（奖章墙） / `_parse_player_medal_progress` / `_medal_icon_url` / `_clean_plated_flag` |
| `plugins/endfield/medals/store.py` | 快照持久化（`current` + `baseline` 两个槽，SQLite/JSON） |
| `plugins/endfield/rendering/medal_stats.py` | F1 `draw_medal_stats_card`（Afterglow；`cards.draw_medal_stats_card` 转调） |
| `plugins/endfield/rendering/medal_missing.py` | F2 `draw_medal_missing_card`（Afterglow；`cards.draw_medal_missing_card` 转调），含奖章墙 SVG |
| `plugins/endfield/rendering/medal_common.py` | F1/F2 共用部件：古铜强调色、统计格、奖章块、分页、奖章图与档位徽记的缩放内联 |
| `plugins/endfield/catalog/commands.py` | 奖章命令解析（`MEDAL_ALIASES` / `MEDAL_REFRESH_ALIASES` / `MEDAL_MISSING_ALIASES`） |
| `plugins/endfield/handlers.py` | `_handle_medal` / `_handle_medal_missing` |
| `plugins/endfield/catalog/refresh.py` | 公共快照按需/手动刷新、成功检查冷却、失败指数退避、修订检测 |
| `plugins/endfield/catalog/snapshot_store.py` | current/baseline/修订指纹的原子持久化 |

---

## 4. 关键技术点（易错记录，勿推翻）

### 4.1 森空岛 `level` 对 `initLevel>1` 的章存在偏移
- 实际档位 `real_level = skland.level + initLevel - 1`。
- 全游戏仅“谷地调查者奖章”（`initLevel=2`，2→3 升级）受影响；其余可升级章 `initLevel=1` 无偏移。
- 等级横条按账号**已拥有**的 `real_level`（颜色）统计，未升满判定 `can_be_upgraded and real_level < max_level`。
- 完整数据对比见 `docs/history/bugfix_medal_investigator_max_tier.md`（权威）。

### 4.2 图标档位规则
- 图标 URL 格式为 `{AKEDATA_ICON_BASE}/{achvId}_lv{NN}.png`（每档一张；单档章只有 `_lv01`）。
- 未获得 → 显示 **init 档**（`_lv{initLevel}`）；未升满左卡 → **当前档**（`_lv{real_level}`），右卡 → **下一档**（`_lv{real_level+1}`）；F1 新增列表 → max 档。
- 统计区档位徽记用三档 PNG（`assets/image/endfield/medal_{gold,silver,iron}.png`，3=金 / 2=银 / 1=铁），缺图的档位只显示数值。

### 4.3 描述 ≠ 条件（两个不同字段）
| 卡片显示 | AKEData 字段 | 渲染样式 |
|---|---|---|
| 描述 | `levelInfos[L].completeDesc` | `--text`，17px，行高 1.55 |
| 获取条件 | `levelInfos[L].conditions[].desc`（去重合并） | `--text-2`，15px，行高 1.55，无前缀 |

顶层 `entry.desc` 在生产数据里**恒为空**，不要使用该字段。条件文本本身已含数值（如“收集4份”），无需再显示 `progressToCompare` 阈值；森空岛不提供玩家当前进度。

### 4.4 JSON key round-trip
`tier_desc` / `tier_cond` 这类 `dict[int,str]` 经 `medal_snapshot.json` 存盘后 key 会变成字符串。查询统一走 `_tier_text(d, lv)`（兼容 int/str key），否则会查空。

### 4.5 关联键
`md5(achv_id) == 森空岛 achievementData.id`（实测 115/115 命中），比按名字关联可靠（不受命名滞后影响）。详见 `docs/reference/skland_medal_id_mapping.md`。

### 4.6 共享引用陷阱
同一枚章可能同时进 F2 的 `not_maxed` 和 `not_plated`，故选档时用 `dataclasses.replace(...)` 复制副本，避免后写覆盖。

### 4.7 奖章墙（F2 页头右侧）
- `achieve.display` 是**槽位 → hex id 的映射**，按槽位排布，不能使用 `achieveMedals` 的数组顺序。
- 槽位范围为 1–10；奇数上排、偶数下排，同列两格相邻。上排 1/3/5/7/9、下排 2/4/6/8/10；列号 = `(slot-1)//2`，排号 = `(slot-1)%2`。无效槽位在截断前过滤。
- **空槽背景为尖顶六边形**，上下为顶点、左右为直边。空槽裁形为 `polygon(50% 0,100% 25%,100% 75%,50% 100%,0 75%,0 25%)`；奖章本体不裁形，保留伸出六边形的复杂装饰。
- 几何尺寸（`medal_missing.py` 的 `SLOT_*` / `WALL_*`）设定单格 80×92、列步距 88、行间距 72、下排右移 44，章图 97×97 方形画布居中，容器允许边角伸出；蜂窝背板向外扩 9px，整面墙 494×182（上下各多 1px 给背板的明暗描边），伸进表头右内边距 6px。
- **图标映射**先通过 `md5(achv_id)` 匹配快照记录，再区分当前档位和镀层状态，见下表。普通图按 `max(real_level, init_level, 1)` 选档，并限制在 `max_level` 内；镀层图固定使用最高档位，不能把镀层当作下一等级。

| 状态 | AKEData 高清资源 | 森空岛备用资源 |
|---|---|---|
| 普通章 | `medaliconbig/{achv_id}_lv{tier:02d}.png` | 按实际档位取 `reforge3Icon` / `reforge2Icon` / `initIcon` |
| 已镀层 | `medaliconbig/{achv_id}_lv{max_level:02d}_plating.png` | `platedIcon` |

**2026-09-30 更正**：AKEData 有高清镀层图，后缀是 `_plating`，不是 `plated`。规则直接来自 [AKEData 的 v3-table-data.js](https://www.akedata.wiki/plugin/js/v3-table-data.js) 中 achievement detail 的 `plating.icon`。实测版本 `1.5.3@10506507-7` 的 `AchievementTable` 中全部 **34/34** 个可镀层条目都能按上述规则下载并解码为 **400×400 PNG**。例如：

- 银档示例为 `achv_fac_settlement_wuling_1_lv02_plating.png`。
- 金档示例为 `achv_bat_defeat_ruanyi_lv03_plating.png`。
- 资源目录为 `https://data.akedata.wiki/public/images/assets/beyond/dynamicassets/gameplay/ui/sprites/medaliconbig/`。

下载行为与空态：
- 优先加载高清图，仅对失败的格子加载 `fallback_icon_url`（森空岛同档位图）；分页复用下载结果。快照未知或无法确认支持镀层时直接使用森空岛图，不拼接猜测路径。
- 已镀层但两源都缺图时显示“图标暂缺”，保留槽位和章名；不能替换为普通章图或视作未设置。
- 部分展示位未设置时，使用六边形凹槽补齐十格；已设置但缺图的格子在同一凹槽上加虚线六边形轮廓和“图标暂缺”。游戏局部参考图已确认：放射刻线和 ENDFIELD 字样是空槽的设计底纹，不能当作杂质删除（矢量重绘，非游戏原始贴图）。
- 完全没有展示奖章时采用紧凑标题，不铺整面空墙。奖章墙和计数小块只出现在第一页。
- 整面墙渲染为**一张 SVG 图**（`wall_svg`），包含金属渐变背板 + 沿外轮廓的内阴影 + 上暗下亮 1px 描边，十格按槽位顺序叠放，章图以 data URI 内嵌。实现不使用 `Composite`，因为 Composite 图层内的 SVG 按 render-server 的固定尺寸（`rasterizeSvg.size`）栅格化会导致 494px 宽的背板模糊，而 SVG `Image` 按绘制的设备宽度栅格化。SVG 内不放 `<text>`，END / FIELD 与“图标暂缺”均预先转为路径。

可复现预览（只使用公开图标和合成玩家进度，不读取账号凭据，不修改 bot 快照；需要 render-server）：

```bash
.venv/bin/python scripts/render/render_endfield_medal_missing_preview.py
```

输出至 `output/medal-missing-card/`，涵盖定稿同数据（`mockup`）、全部集齐、只有一组、单枚、多页（截断提示）、长文案、缺图（列表“无图”+ 墙上“图标暂缺”）、墙只设三格、墙空两格。章图默认从 `output/medal-missing-real-icons/` 读取（AKEData 原图文件名）。

### 4.8 长文案与分页
- 文案不限制行数；未升满标注“当前档位 / 升级后”，未镀层标注“镀层前 / 镀层后”，两侧都保留各自图标、描述与条件。
- F1 每页最多 40 枚（超出时均分成偶数枚一页），每页都带统计面板，页脚右侧写页码。
- F2 每页最多 40 个块（未获得一枚算 1，未升满 / 未镀层的一对前后卡算 2），尽量均分，不拆开未获得的一行两枚；分页不拆开单枚章的前后对照，也不改动业务层已有的缺章条目上限。
- F2 各页统计始终显示完整计数，分组标题注明本页条数与该组总数（“本页 38 / 共 120 枚”），页脚右侧写页码；图片只加载一次，分页复用。渲染错误正常抛出。

---

## 5. bot 实测步骤

前置条件为私聊 `/zmd 绑定` 绑定一个森空岛账号（手机号验证码）。

1. 首次查询时服务自动拉取 AKEData 全量 + 上一版本基线以**构建快照**；也可执行 `/zmd 奖章 刷新` 立即强制刷新并返回统计卡，无需首次手动初始化。
2. **验证 F1** 时发送 `/zmd 奖章`，冷却期内读快照生成统计卡，到期后等待版本检查或更新；需核对副标题“版本 X”、两行统计（总数+三级 / 可镀层·可升级·新增）、新增列表双列、每条描述+条件。
3. **验证 F2** 时发送 `/zmd 奖章 缺章`，使用绑定账号查询森空岛进度；需核对统计行（已拥有 / 版本总数 + 三级已有）、表头计数小块与各组标题一致、未获得双列、未升满左右双卡（当前档→升级后，两图标不同）、页头右侧奖章墙 10 枚蜂窝排布（金/银档与镀层图标各自对应）。

> 网络：AKEData / `zonai.skland.com` 直连即可；森空岛发码 `as.hypergryph.com` 若开**美国代理**会不通（push github 才需代理，两者互斥）。

---

## 6. 测试

```bash
pytest tests/test_endfield_medal.py          # 36 passed
pytest tests/test_endfield_medal_missing_card.py   # F2：分组面板、古铜底线、无逐条色条、蜂窝坐标、空槽/缺图、分页
pytest tests/test_endfield_medal_stats_card.py     # F1
pytest tests/test_endfield_medal.py tests/test_endfield.py   # 全绿
```

---

## 7. 贡献整合（与 upstream 新卡片共存）

upstream 的 `draw.py` / `service.py` 后续新增了日历 / 心情 / 账号等卡片。本模块的奖章函数（`draw_medal_*` / `_medal_*` / `build_medal_*` / `fetch_akedata_*`）均为**独立新增**，与 upstream 卡片函数不重名，可共存。逐文件整合要点：

- **`models.py`** 追加 `Medal*` 相关 view，无冲突。
- **`commands.py`** 追加 `MEDAL_*_ALIASES` 与解析分支。
- **`service.py`** 在 `EndfieldService` 中追加奖章方法（独立），共享的 `_i18n_text` / `_to_int` 等已是模块级工具。
- **`akedata_client.py`** 与 **`medal_store.py`** 为新文件，直接加入。
- **`draw.py`** 追加奖章渲染函数；共享的 `_draw_neutral_card` / `_prepare_assets` / `_image_data_urls` / `_local_image_data_url` 复用现有实现。
- **`__init__.py`** 在 `dispatch` 中追加 `medal_view` / `medal_refresh` / `medal_missing` 分支，并逐行合并主要冲突所在的 `import` 区。
- **`assets/image/endfield/medal_grade*.png`** 为新增资源，直接加入。

建议逐文件 `merge`，冲突基本集中在 `__init__.py` 的 import / dispatch 与 `draw.py` / `service.py` 的 import 区。

---

## 8. 依赖

- AKEData 直连访问 `zonai.skland.com`。
- 森空岛通过 `as.hypergryph.com`（发码 / 绑定）与 `zonai.skland.com`（查询）访问。
- 卡片截图依赖 Playwright Chromium。
- 运行环境要求 Python ≥3.10（<3.14）。
