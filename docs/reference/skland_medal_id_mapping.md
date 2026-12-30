# 森空岛奖章数据解析 + 跨源 id 对比

> 分支为 `dev`，创建于 2026-07-28。
> 性质：实证调研文档。记录森空岛 `achieveMedals` 解析经验、三源 id 关系、跨源关联方式。
> 配套实现：`plugins/endfield/catalog/service.py` 的 `build_medal_missing_view` / `_parse_player_medal_progress`。

---

## 0. 一句话结论

森空岛 `achievementData.id`（32 位 hex）= **`md5(游戏 achv_id)`**。它和 FZ/Warfarin 的 `achv_*` id 是**哈希一一对应**关系（2026-07-28 实测 **115/115** 命中，且能解释全部 136 枚玩家进度）。

→ 个人缺章（F2）应**按 `md5(FZ.medal_id) == 森空岛 hex` 关联**，而不是按 name。按 name 关联会因“命名滞后”出错（见 §6 武陵案例）。

> ⚠ 本文推翻了 `handoff_medal_module.md` §4 与 `handoff_medal_f2_fix.md` 早先的结论“id 命名空间不同、不能按 id 关联”。该结论此前仅做了**直接相等**比较（`achv_*` ≠ hex），未测试哈希关系。以本文为准。

---

## 1. 三源 id 命名空间对比

| 源 | id 形态 | 来源 | 示例 |
|---|---|---|---|
| **FZ Wiki** | `achv_*`（语义 id） | 游戏客户端数据 dump | `achv_fac_coupon_wuling_5` |
| **Warfarin Wiki** | `achv_*`（语义 id） | 游戏客户端数据 dump | `achv_fac_coupon_wuling_5` |
| **森空岛**（官方 API） | 32 位 hex | **`md5(achv_id)`**（推测由森空岛侧计算） | `f10835a082696394a1a69f0bc212e045` |

- **FZ ↔ Warfarin** 的 `achv_` id **直接相等**（实测武陵调度系列 `_1/_2/_3` 逐枚一致）。
- **FZ → 森空岛**满足 `md5(achv_id) == 森空岛 hex`（实测 115/115）。
- 森空岛 `card/detail` 响应里**不暴露** `achv_` id，整张 `achievementData` 表无该字段；只能靠 md5 反查或 name。

**所以森空岛虽然是官方 API，但它不直接使用客户端的 `achv_` id，而是使用独立的一套 hex id——这套 hex 恰好是 `achv_` 的 MD5。**

---

## 2. 森空岛 `achieveMedals` 结构解析

端点：`GET /api/v1/game/endfield/card/detail?roleId=&serverId=`（签名 GET，query 入签名）。

路径：`data.detail.achieve.achieveMedals[]`。**只有已获得的奖章在列表里**——不在列表即未获得，这是 F2 交叉比对的驱动逻辑。

每枚结构（实测，2026-07-28）：

```
achieveMedals[i]
├─ achievementData   # 静态元数据（10 字段）
│   ├─ id            # 32 位 hex = md5(achv_id)  ← 跨源关联主键
│   ├─ name          # 中文名（可能与 FZ 不一致，见 §6）
│   ├─ initIcon / reforge2Icon / reforge3Icon / platedIcon  # 各等级/镀层图标
│   ├─ cateName / cate        # 分类名 / 分类 id
│   ├─ canCertify             # 可否镀层（对应 FZ canBePlated）
│   └─ initLevel              # 初始等级
├─ level            # 玩家当前等级
├─ isPlated         # 是否已镀层（bool，偶有字符串 "true"）
└─ obtainTs         # 获得时间戳
```

`achieve` 容器另有 `count`（计数）与 `display`（奖章墙，见 §2.1）。样本：`count=111`、`achieveMedals` 长度 111、去重 name 后 110（命名滞后导致同名重复 1 枚，见 §6）。此前版本记录的样本为 `count=136` / 去重后 135。两组数字是不同账号或不同时间的单账号快照（具体来源待补注日期），与 §3 的“115/115”核验命中数不是同一口径，不应互相比对。

### 解析注意事项

1. **`isPlated` 不恒为 bool**，实测多为 bool，但需兼容字符串 `"true"/"1"/"yes"`（见 `_parse_player_medal_progress`）。
2. **`id` 是 hex 而非 achv_**，直接与 FZ `medal_id` 比较相等会全部不匹配（这是上一轮排查误判的原因）。
3. **`name` 不可作主键**，命名滞后会导致重名（§6），按 name 去重会遗漏奖章。
4. **`level`** 表示玩家当前奖章等级，`achievementData` 中的 `initLevel` 表示该奖章初始等级，两者不可混淆。

### 2.1 奖章墙 `display`（不是数组）

```
achieve.display = {"1": "<hex>", "2": "<hex>", ..., "10": "<hex>"}
```

- **键是展示位槽位序号（1 起，字符串）**，值是 `achieveMedals[].achievementData.id`（即 hex），**不是**数组下标。
  渲染顺序必须按键排序，不能沿用 `achieveMedals` 的数组顺序——两者实测完全不一致。
- **字段值即为可关联的主键 id**，满足 hex = `md5(achv_id)`（与 §3 同一关系），2026-09-29 实测 10/10 全部还原出
  AKEData 奖章记录。因此实现“展示奖章统计”**不需要任何图像识别**，直接按 id 关联即可；
  `achievementData` 里的 `initIcon` / `reforge2Icon` / `reforge3Icon` / `platedIcon` 只是附带的图片字段。
- **槽位序号即蜂窝坐标**（同日对照游戏内名片截图逐格核对）：奇数为上排、偶数为下排，同列两格是相邻的一对
  （上排 1/3/5/7/9，下排 2/4/6/8/10），**不是**“前 5 个一行、后 5 个一行”。列号 = `(slot-1)//2`，排号 = `(slot-1)%2`。
- 上限 10 格，对应游戏名片上玩家自选的 10 枚；未配满时槽位可能少于 10。
- 槽位指向的 hex 实测均能在 `achieveMedals` 里找到（只展示**已获得**的奖章）；代码仍按“可能找不到”做防御处理，未找到时跳过该格。
- 图标按 `level` / `isPlated` 从上述四个图标字段中选择，同样需按 `real_level = level + initLevel - 1` 校正档位（§2 第 4 项）。
  单档章（`max_level == initLevel`）没有 `reforge2/3Icon`，取 `initIcon` 是正确的。
- 在**高清图映射（2026-09-30 核实）**中，AKEData 普通章为 `{achv_id}_lv{tier:02d}.png`，镀层章为
  `{achv_id}_lv{max_level:02d}_plating.png`（同一 `medaliconbig` 目录）。镀层不是新的等级，
  也没有独立的 achv_id；由同一 hex 对应记录的 `canBePlated`、最高档位和玩家 `isPlated` 联合确定。
  森空岛 `platedIcon` 仅作高清图下载失败时的备用，不应一开始就固定选低分辨率图。
  规则来源、34/34 原图核验和渲染空态见 `endfield_medal_guide.md` §4.7。
- 消费方为 `plugins/endfield/catalog/views/medals.py` 的 `parse_player_medal_wall`（F2 缺章卡页头奖章墙）、
  `build_medal_id_index`（hex → AKEData 奖章记录，供展示统计复用）。

---

## 3. `md5(achv_id)` 关联的发现与验证

### 发现过程

按 name 关联得到 135/140（5 枚未获得，其中“武陵调度专家奖章·Ⅴ”靠 suspect 启发式标“可能已拥有”）。怀疑 name 不可靠后，把同 name 的“FZ achv_ id”与“森空岛 hex”并排，发现 hex 长度恒为 32（MD5 形态），于是测试 `md5(achv_id)`。

### 验证（115/115）

对 115 枚 name 能匹配上的章，逐一 `hashlib.md5(achv_id.encode()).hexdigest()`：

```
武陵调度专家奖章·Ⅲ   achv_fac_coupon_wuling_3  → af296578d85f9a96c8e724688ba7dc75  == 森空岛 hex ✓
"Delta救星"         achv_adv_tundra_fixablerobot → 33172f3001913a07df3099afdb36d68d == 森空岛 hex ✓
...（115 枚全部相等）
hash matches: {'md5(achv)': 115} out of 115
```

排除了其它候选（`sha1(achv)[:32]`、`md5(name)`、`md5(achv+name)` 均为 0 命中）。

### 反向解释（136 个 hex 全部对得上）

把 FZ 140 枚的 `achv_id` 各取 md5，得到 140 个 hex；玩家森空岛 136 个 hex **全部**落在这 140 个里（剩 4 个 = 真未获得的活动章）。无孤立的、无法解释的 hex，说明 md5 关系完备，没有“另一种 hash”的混入。

### 武陵命名 bug 的彻底定论

直接计算 5 个 achv_ id 的 md5，比对玩家 hex：

| achv_ id | md5 | 在玩家账号? | 森空岛显示名 |
|---|---|---|---|
| `achv_fac_coupon_wuling_4` | `ef51e84a…` | ✓ 拥有 | 武陵调度专家奖章·Ⅳ |
| `achv_fac_coupon_wuling_5` | `f10835a0…` | ✓ **拥有** | 武陵调度专家奖章·Ⅳ（标错，实为·Ⅴ） |

→ 玩家**其实拥有·Ⅴ**（id `_5` 的 hex 在账号里），森空岛只是把它和真·Ⅳ一样标成“·Ⅳ”。按 name 关联会把 `_5` 漏判为未获得；按 md5-id 则精确归属为已获得。

---

## 4. 三源字段对照（奖章相关）

| 用途 | FZ 单件 `entry` | Warfarin `/cn/medals` | 森空岛 `achievementData` |
|---|---|---|---|
| 跨源主键 | `id`（`achv_*`） | `id`（`achv_*`） | `id`（**hex = md5(achv_*)**） |
| 名称 | `name` | `name` | `name`（可能滞后） |
| 最高等级 | 推导：`levels[-1].level` | `maxLevel`（直字段） | （静态表无；`initLevel` 非最高） |
| 可升级 | 推导：`len(levels)>1` | `canBeUpgraded`（直字段） | （无，靠 FZ 推导） |
| 可镀层 | `canBePlated` | `canBePlated` | `canCertify` |
| 分类 | `categoryName`/`categoryId` | `categoryName` | `cateName`/`cate` |
| 图标 | `iconUrl`（补 `@raw`） | `icon` | `initIcon`/`reforge*Icon`/`platedIcon`（按 level+isPlated 选） |
| 玩家等级 | — | — | `level`（外层 `achieveMedals[i].level`） |
| 玩家镀层 | — | — | `isPlated`（外层） |

要点：**静态元数据（最高等级、可升级、可镀层）以 FZ 为准**（Warfarin 次之），森空岛只提供**玩家进度**（level/isPlated/是否在列表）。F2 = FZ 元数据 × 森空岛进度，靠 md5-id 关联。

---

## 5. 跨源关联实现方式

代码在 `plugins/endfield/catalog/service.py`：

1. **`_parse_player_medal_progress(raw)`** 解析森空岛响应，返回 `(by_hex, by_name)` 两个 dict：
   - `by_hex` 以 `achievementData.id`（hex）为键，值为 `MedalProgressView(level, plated)`，作为**主键**。
   - `by_name` 以规范化 name（经 `_norm_medal_name` 去空白+去引号）为键，值同上，作为**回退匹配**。

2. **`build_medal_missing_view(...)`** 遍历 FZ 快照中的每枚奖章：
   ```python
   achv_id = medal.medal_id or ""
   info = (progress_by_hex.get(hashlib.md5(achv_id.encode()).hexdigest())
           if achv_id.startswith("achv_") else None)
   if info is None and medal.name:           # 兜底：FZ 无 achv_ id 时按 name
       info = progress_by_name.get(_norm_medal_name(medal.name))
   if info is None: not_obtained             # 未获得
   else: 按 can_be_upgraded/can_be_plated 判未升满/未镀层
   ```

保留 name 回退匹配的原因：FZ 单件档案实测 100% 含 `achv_` id，回退分支基本不触发；但保留该分支可兼容未来 FZ 缺失 id 的异常条目（此时回退按 name 匹配，避免将已获章漏判）。主路径仍为 md5-id，不受命名滞后影响。

原基于 name 的 `_base_name`/`_ROMAN_SUFFIX` 与 `suspect_names`（“可能已拥有”启发式）**已删除**。md5-id 精确判定后不再需要猜测；`models.MedalMissingView.suspect_names` 与 `draw.py` 的 suspect 渲染/CSS 一并移除。

---

## 6. 命名滞后案例：武陵调度专家奖章·Ⅳ/·Ⅴ

**背景**：官方曾因命名错误把 `achv_fac_coupon_wuling_5` 和 `_4` 重名（都叫·Ⅳ），后客户端修正 `_5` 为·Ⅴ。各源跟进程度不同：

| 源 | `_4` 显示名 | `_5` 显示名 |
|---|---|---|
| FZ（跟进修正） | 武陵调度专家奖章·Ⅳ | 武陵调度专家奖章·Ⅴ |
| Warfarin（滞后） | 武陵调度专家奖章·Ⅳ | 武陵调度专家奖章·Ⅳ（未跟进） |
| 森空岛（滞后） | 武陵调度专家奖章·Ⅳ | 武陵调度专家奖章·Ⅳ（未跟进） |

按 name 关联出错的原因：玩家拥有 `_5`，森空岛上报 name“·Ⅳ”，与 FZ 真·Ⅳ（`_4`）重名 → 按 name 把 `_5` 当成 `_4`，结果 FZ 的 `_5`（·Ⅴ）被判“未获得”（135/140，漏 1）。

md5-id 的修复方式：`_5` 的 hex = `md5(achv_fac_coupon_wuling_5)`，与 name 无关；该 hex 在玩家账号 → 直接判为已拥有。owned 从 135 升到 136，未获得从 5 降到 4（仅剩 4 枚活动章）。

凡属“同系列多等级 + 历史命名修正”的奖章都可能重名。只有 id（及其 md5）是稳定主键。

---

## 7. 调试方法与脚本

复现这套结论的脚本（在 `scripts/`，均为 `_dev_*` 一次性调研工具）：

| 脚本 | 用途 |
|---|---|
| `_dev_id_compare.py` | FZ ↔ Warfarin 的 `achv_` id 逐枚对照（证两源同命名空间），打印 FZ entry 全字段 |
| `_dev_hex_vs_achv.py` | 森空岛 hex ↔ FZ `achv_` id 并排（读本地 dump + snapshot） |
| `_dev_verify_view.py` | 打印 `build_medal_missing_view` 三段结果 + 潜能章状态（md5-id 关联后） |
| `_dev_medal_repl.py` | 主力：命令行手动测 F1/F2（发码/手机登录/重查，token 缓存复用） |
| `_dev_fz_inspect.py` | FZ 单件 entry 16 字段（确认无 hex id） |
| `_dev_match_check.py` | FZ vs 森空岛 name 匹配率（旧 name 方案的基准） |

### 获取一份真实 dump 的流程

```bash
PYTHONPATH=. .venv/Scripts/python.exe scripts/_dev_medal_repl.py 奖章 刷新   # 建 FZ 快照（~2min，含丢页重试）
PYTHONPATH=. .venv/Scripts/python.exe scripts/_dev_medal_repl.py 发码 <手机号>
PYTHONPATH=. .venv/Scripts/python.exe scripts/_dev_medal_repl.py 手机登录 <手机号> <验证码>
# → card/detail dump 落 data/_manual_test/card_detail_raw_<ts>.json，token 缓存到 .token_cache
PYTHONPATH=. .venv/Scripts/python.exe scripts/_dev_medal_repl.py 重查        # 之后用缓存 token 重查，无需再发码
```

### 验证 md5 关联的一行式

```python
import hashlib, json, glob
from plugins.endfield.catalog.service import _norm_medal_name
raw = json.load(open(sorted(glob.glob('data/_manual_test/card_detail_raw_*.json'))[-1], encoding='utf-8'))
sk = {m['achievementData']['id'] for m in raw['data']['detail']['achieve']['achieveMedals']}
snap = json.load(open('data/endfield/medal_snapshot.json', encoding='utf-8'))
fz = [(m['medal_id'], m['name']) for m in snap['current']['medals']]
hits = sum(hashlib.md5(a.encode()).hexdigest() in sk for a, _ in fz if a.startswith('achv_'))
print(f'md5 命中 {hits}/{len(fz)}')
```

---

## 8. 不要重复做的事 / 历史教训

- **不要按 name 做主关联键**——命名滞后会导致重名（武陵·Ⅳ/·Ⅴ实证）。name 仅作回退匹配。
- **不要将 achv_ 与 hex 直接比较相等**——它们是 md5 关系，不是相等关系。这是上一轮排查误判“id 不可行”的根因。
- **FZ/Warfarin 的 achv_ id 是可信主键**——两源直接相等，且 md5 后等于森空岛 hex。
- **FZ 快照要抓全**——丢页会让 owned 计数偏低、把已拥有的章误判未获得。（原 FZ 快照抓取曾加重试补齐丢页；现主源为 AKEData，FZ 抓取已删除。）务必确认快照完整再下结论。
- **suspect 启发式已删除**——md5-id 精确后无需“可能已拥有”猜测；若日后发现 md5 关系被森空岛修改，再考虑回退方案。

---

## 9. 相关文档

- `docs/history/endfield_medal_stats.md` 记录早期需求与统计口径（§6 已更正为按 md5-id 关联）。
- `docs/features/endfield_medal_guide.md` 为现行蚀刻章模块维护说明（文中提及的 `handoff_medal_module.md` 与 `handoff_medal_f2_fix.md` 未收录在仓库中）。
- `docs/reference/skland_endfield_ui_data_inventory.md` §4.7 记录森空岛 `achieve` 字段结构来源。
- `docs/reference/skland_endfield_personal_api.md` 记录森空岛签名 GET 与 `card/detail` 端点。
