# AKEData 取数指南（终末地）

> 本文面向需要从 [AKEData](https://www.akedata.wiki) 获取数据的开发者，内容自包含，示例使用 Python 标准库（可直接运行，不依赖任何框架）。
> 数据基于 2026-07-29 的版本 `1.4.4@8764515-7` 实测；表结构随游戏更新可能变化，但取数流程不变。

---

## 0. AKEData 是什么

AKEData 是明日方舟：终末地的同人数据站，数据**直接来自游戏客户端的 TableCfg**（官方配置表），字段最贴近客户端、CDN 稳定。

两个域名：
- **站点**为 `www.akedata.wiki` / `cf.akedata.top`（前端页面，走 service worker，**不要从此处抓取数据**）。
- **数据 CDN** 为 `data.akedata.wiki`（原始 JSON，**直接请求该域名**）。

- 数据接口以[上游 `DATA_API.md`](https://github.com/NagiYume/AKEDatabase/blob/main/DATA_API.md)为准。格式变更见[上游公告 #22](https://github.com/NagiYume/AKEDatabase/issues/22)。
- 站点“设置 → Game data”可切换数据源域名与数据版本，便于在浏览器里对照（摘自已删除的旧笔记，未核对）。

JSON、图片和 AKEGF 公钥目录请求都应带可识别的 `User-Agent`。机器人使用下面的项目标识，部分数据资源还使用 `Referer`。
```
User-Agent: otae-bot/1.0 (+https://github.com/otae-1204/otae-bot-entari)
Referer: https://cf.akedata.top/
```

---

## 1. 三步流程

所有模块的数据均按同一流程读取：

1. **读取 manifest 定位版本目录**，`manifest.json` 给出每个版本的 `tableCfgPath`。
2. **请求配置表 JSON**，路径为 `<dataBase>/<tableCfgPath>/<表名>.json`。
3. **解析名称与描述并获取图标**，名称字段为 text-id，需查询 `I18nTextTable_CN`；查找新图标时使用资产索引给出的根目录和相对路径。

下面逐步展开。

---

## 2. 第一步：manifest 定位版本

```
GET https://data.akedata.wiki/manifest.json
```

结构：
```jsonc
{
  "schemaVersion": 1,
  "latest": "1.4.4@8764515-7",            // 当前版本 id
  "sharedRevision": "2026-07-23T...",      // 资源公共修订
  "versions": [                            // 已发布版本列表（顺序无保证）
    { "id": "1.4.4@8764515-7", "tableCfgPath": "public/1.4.4/8764515-7/TableCfg", ... },
    { "id": "1.4.4@8692565-6", "tableCfgPath": "public/1.4.4/8692565-6/TableCfg", ... },
    { "id": "1.3.3@8190425-29", "tableCfgPath": "public/1.3.3/8190425-29/TableCfg", ... },
    ...
  ]
}
```

- **版本 id** 格式为 `游戏版本@资源修订-子修订`，如 `1.4.4@8764515-7`。`@` 前两段（`1.4`）随**游戏大版本**变化；同一大版本包含多个资源修订（`1.4.4` 下有 -5/-6/-7），它们的数据通常一致。
- **`versions[]` 保留了多个历史版本**，每个版本的 `tableCfgPath` 都能独立访问——这是 AKEData 的一大优势：**可获取任意历史版本的数据做对比**（无需自行存档）。
- 按 `latest` 精确查找对应条目，用它的 `tableCfgPath` 获取当前版本的表。
- `schemaVersion` 当前是 `1`。遇到新版本时，机器人会在冷启动时报错。运行中的刷新会限频告警并继续使用上一份有效清单，避免按未知结构清表。

```python
import urllib.request, json

DATA = "https://data.akedata.wiki"
HDRS = {"User-Agent": "my-app/1.0 (contact: dev@example.com)", "Referer": "https://cf.akedata.top/"}

def get_json(path):
    req = urllib.request.Request(f"{DATA}{path}", headers=HDRS)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)

manifest = get_json("/manifest.json")
if manifest.get("schemaVersion", 1) != 1:
    raise RuntimeError(f"未知 manifest schemaVersion={manifest['schemaVersion']!r}，见 AKEDatabase#22")
latest = manifest["latest"]
table_cfg = next(v["tableCfgPath"].lstrip("/") for v in manifest["versions"] if v["id"] == latest)
# → "public/1.4.4/8764515-7/TableCfg"
```

---

## 3. 第二步：取表

用选中版本的 `tableCfgPath` 和表文件名拼接 URL。
```
https://data.akedata.wiki/<tableCfgPath>/<表名>.json
```

### 按需读取资产索引

生产环境用 `manifest.json` 监测版本变化。列举表文件、定位共享 Json 或图片时，再读取 [`asset-sync-index.json`](https://data.akedata.wiki/asset-sync-index.json)。索引的 `schemaVersion` 当前是 `2`，遇到不同版本应查阅[上游公告 #22](https://github.com/NagiYume/AKEDatabase/issues/22)。

- 配置表清单从 `tableCfgData.versions[版本 ID].files` 读取。先确认同一条目的 `root` 与 manifest 的 `tableCfgPath` 完全相同。两个入口独立更新，如果索引暂未收录该版本，已知表名仍可按 manifest 路径读取。
- 共享 Json 和图片分别使用 `datasets.json` 和 `datasets.images`。从对应的 `files` 选择相对路径，并与该数据集的 `root` 拼接。历史 TableCfg 版本与共享资源的更新周期各自独立。
- 路径区分大小写。对根目录和相对路径以 `/` 拆分，再对每段用 `urllib.parse.quote(segment, safe="")` 编码，最后用 `/` 连接。这样能保留目录结构，并正确处理空格、中文、`#`、`?` 等字符。
- 机器人按需读取索引，缓存窗口最长一小时。索引和表共用磁盘配额与条件请求机制。磁盘副本过期时用 `ETag` 或 `Last-Modified` 验证，收到 `304` 时复用已有正文。

从仓库根目录运行下面的命令，可以查看当前表清单和上一游戏版本的表增删差异。

```bash
.venv/bin/python -m scripts.endfield.inspect_endfield_akedata --list-tables
```

### 表的通用结构

几乎所有表顶层都是 **dict（对象）**，**key 是实体 id**，value 是该实体的字段：

```jsonc
{
  "chr_0002_endminm": { "charId": "chr_0002_endminm", "name": {"id": -7078064683023630592, "text": ""}, "rarity": 5, ... },
  "chr_0003_endminf": { ... }
}
```

**实体 id 按前缀区分模块**：

| 前缀 | 模块 | 示例 |
|---|---|---|
| `chr_` | 角色 | `chr_0002_endminm` |
| `eny_` | 敌人 | `eny_0007_mimicw` |
| `wpn_` | 武器 | `wpn_claym_0003` |
| `item_` | 物品 / 装备 / 消耗品 | `item_equip_t0_parts_...`、`achv_adv_tundra_box_1` |
| `achv_` | 奖章（成就） | `achv_adv_tundra_box` |
| `dung…` | 关卡（地下城） | `dung01_actmonster01` |
| `suit_` | 装备套装 | `suit_agi01` |

### 字段的三种形态

1. **text-id 字段**（名称、描述等文本）形如 `{"id": <整数>, "text": ""}`。`text` 几乎总是空的，**必须用 `id` 查询 I18n**（见第 4 步）。
2. **标量字段**（数值/枚举）如 `rarity: 5`、`profession: 2`、`weaponType: 1`。枚举值是数字，含义需查询对应的“枚举表”（如职业查询 `CharProfessionTable`）。
3. **嵌套/关联字段**（如 `attrTemplateId`、`suitID`、`levelTemplateId` 等）以其他表的 key 作为值，用于跨表关联。

---

## 4. 第三步：解析文本（I18n）

所有中文文本都在一张大表里：

```
GET https://data.akedata.wiki/<tableCfgPath>/I18nTextTable_CN.json
```

- **约 17 MB，13.8 万条**，结构 `{ "<text-id 字符串>": "中文文本" }`。
- **key 是 text-id 的字符串形式，可能是负数或很大的整数**，如 `"-9223254181335467105"`。
- 解析方式：`i18n[str(entry["name"]["id"])]`。

```python
i18n = get_json(f"/{table_cfg}/I18nTextTable_CN.json")   # 只抓一次，缓存起来复用

def text(i18n, text_field):
    """text_field 形如 {"id": -7078064683023630592, "text": ""} → 中文"""
    if not isinstance(text_field, dict):
        return ""
    return i18n.get(str(text_field.get("id")), "") or text_field.get("text", "")
```

> ⚠️ I18n 体积较大且每次版本更新才变化，**务必本地缓存**（落盘或内存长驻），不要每条数据都重复请求。

---

## 5. 第四步：取图标

以下是已有 sprites 图标常用的路径模板。查找实际文件时，用资产索引的 `datasets.images.root` 和 `files`。

```
BASE = https://data.akedata.wiki/public/images/assets/beyond/dynamicassets/gameplay/ui/sprites
```

| 模块 | 路径模板 | 说明 |
|---|---|---|
| **角色头像** | `BASE/charremoteicon/icon_<charId>.png` | 如 `icon_chr_0002_endminm.png` |
| **物品 / 通用** | `BASE/itemiconbig/<iconId 或 id>.png` | 优先用条目里的 `iconId`，没有就用 `id` |
| **敌人** | `BASE/monstericonbig/<enemyId>.png` | 如 `monstericonbig/eny_0007_mimicw.png` |
| **奖章** | `BASE/medaliconbig/<achvId>_lv<NN>.png` | `NN` = 该奖章最高等级（零填充，如 `_lv03.png`） |
| **关卡** | `BASE/dungeon/<dungeonPicPath>_bg.png` | `dungeonPicPath` 取自 DungeonTable 条目 |
| **活动** | `BASE/activity/<tabImg>.png` | `tabImg` 取自 ActivityTable 条目 |

（规则从站点 `v3-table-data.js` 反推，覆盖了主要模块；个别子资源可去该 JS 里查。）

---

## 6. 各模块速查（表清单）

> 条目数为 1.4.4 实测；“主键”指顶层 dict 的 key 前缀；“名字来源”指 name 字段所在表。

### 角色
| 表 | 条目 | 主键 | 用途 / 关键字段 |
|---|---|---|---|
| `CharacterTable` | 31 | `chr_` | 角色主表：`charId`、`name`、`profession`、`rarity`、`weaponType`、`mainAttrType`、`subAttrType`、`department`、`cvName`、`defaultWeaponId` |
| `CharGrowthTable` | 31 | `chr_` | 成长：`skillGroupMap`（技能）、`talentNodeMap`（天赋）、`skillLevelUp`、`charBreakCostMap`（突破消耗） |
| `CharacterPotentialTable` | 31 | `chr_` | 潜能：`potentialUnlockBundle` |
| `CharProfessionTable` | 6 | — | 职业枚举（`profession` 数字 → `name`/`iconId`） |

> 角色名字：`CharacterTable[id].name`；头像：`charremoteicon/icon_<charId>.png`。

### 敌人
| 表 | 条目 | 主键 | 用途 / 关键字段 |
|---|---|---|---|
| `EnemyTable` | 359 | `eny_` | 敌人实例：`enemyId`、`attrTemplateId`、`modelId`、`isDangerous`、`templateId`（**无 name**） |
| `EnemyTemplateDisplayInfoTable` | 84 | `eny_` | **名字在这**：`name`、`nickname`、`description`、`abilityDescIds`、`tags` |
| `EnemyAttributeTemplateTable` | 131 | `eny_` | 属性：各种抗性（`cryst/fire/natural/physical/pulseResistance`）、韧性（`maxResilience`…） |
| `EnemyAbilityDescTable` | 170 | — | 能力描述：`name`、`description` |

> ⚠️ EnemyTable 没有名字字段——**名字在 `EnemyTemplateDisplayInfoTable`**（按 `enemyId` 或 `templateId` 关联）。EnemyTable(359) 是每个敌人实例，DisplayInfo(84) 是合并后的展示模板。

### 武器
| 表 | 条目 | 主键 | 用途 / 关键字段 |
|---|---|---|---|
| `WeaponBasicTable` | 76 | `wpn_` | 武器主表：`weaponId`、`engName`、`weaponDesc`、`rarity`、`weaponType`、`maxLv`、`weaponSkillList`、`levelTemplateId`、`breakthroughTemplateId` |
| `WeaponBreakThroughTemplateTable` | 30 | — | 突破模板（`list`） |
| `WeaponTalentTemplateTable` | 2 | — | 天赋模板（`list`） |
| `WeaponUpgradeTemplateTable` | — | — | 升级数值模板 |

> 武器的名字字段是 `engName`（text-id）；图标走 `itemiconbig`（武器也是一种 item）。

### 装备
| 表 | 条目 | 主键 | 用途 / 关键字段 |
|---|---|---|---|
| `EquipTable` | 243 | `item_equip_` | 装备：`itemId`、`partType`、`suitID`、`domainId`、`equipAttrModifiers`、`displayAttrModifiers` |
| `EquipItemTable` | 49 | `item_` | 可用装备/消耗：`equipDesc`、`castTime`、`cooldown`、`chargeCount` |
| `EquipSuitTable` | 23 | `suit_` | 套装效果：`equipList`、`list` |
| `EquipEnhanceCostTable` | — | — | 强化消耗 |
| `EquipFormulaTable` 等 | — | — | 装备配方（合成/分解） |

### 物品（总表）
| 表 | 条目 | 主键 | 用途 / 关键字段 |
|---|---|---|---|
| `ItemTable` | 2678 | 多种 | **所有物品的总表**：`id`、`name`、`desc`、`rarity`、`type`、`showingType`、`iconId`、`iconCompositeId`、`sortId1/sortId2` |
| `ItemTypeTable` | 101 | — | 物品类型枚举（`itemType` → `name`） |
| `ItemShowingTypeTable` | 11 | — | 展示类型枚举 |
| `UseItemTable` | 84 | `item_` | 使用效果：`effectType`、`useActions`、`duration` |
| `ItemIconCompositeTable` | 63 | — | 复合图标规则 |

> `ItemTable` 汇总了奖章、装备、材料、消耗品等各类条目，用 `type` / `showingType` 区分类别。图标按 `iconId`（如 `item_achievement_icon`）从 `itemiconbig` 获取。

### 关卡（地下城）
| 表 | 条目 | 主键 | 用途 / 关键字段 |
|---|---|---|---|
| `DungeonTable` | 299 | `dung` | 关卡：`dungeonName`、`dungeonDesc`、`dungeonCategory`、`dungeonSeriesId`、`enemyIds`、`enemyLevels`、`recommendLv`、`rewardId`、`costStamina`、`dungeonPicPath` |
| `DungeonSeriesTable` | 127 | `dung…_group` | 关卡系列：`name`、`desc`、`includeDungeonIds` |

### 活动 / 商店 / 奖章 / 其他
| 表 | 条目 | 主键 | 用途 |
|---|---|---|---|
| `ActivityTable` | 84 | — | 活动：`name`、`desc`、`type`、`timeId`、`tagIds`、`tabImg` |
| `ShopTable` / `ShopGoodsTable` | 30 / 769 | — | 商店分组 / 商品明细（`price`、`moneyId`、`rewardId`、`limitCount`） |
| `AchievementTable` | 140 | `achv_` | 奖章：`name`、`canBeUpgraded`、`canBePlated`、`initLevel`、`levelInfos`、`groupId` |
| `AchievementTypeTable` | 8 | — | 奖章分类（`categoryName`、`categoryPriority`、`achievementGroupData[]`） |
| `RewardTable` | — | — | 奖励内容（被多处 `rewardId` 引用） |
| `Factory*Table` | — | — | 工厂（基建）：建筑/配方 |
| `Spaceship*Table` | — | — | 飞船：技能/制造配方 |
| `ContingencyContract*Table` | — | — | 危机合约 |

> 完整表清单以资产索引中对应版本的 `tableCfgData.versions[版本 ID].files` 为准。

---

## 7. 完整示例：拉角色列表（名字 + 头像 + 职业）

```python
import urllib.request, json

DATA = "https://data.akedata.wiki"
HDRS = {"User-Agent": "my-app/1.0 (contact: dev@example.com)", "Referer": "https://cf.akedata.top/"}
SPRITES = f"{DATA}/public/images/assets/beyond/dynamicassets/gameplay/ui/sprites"


def get_json(path):
    req = urllib.request.Request(f"{DATA}{path}", headers=HDRS)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


# 1) 定位版本
manifest = get_json("/manifest.json")
if manifest.get("schemaVersion", 1) != 1:
    raise RuntimeError(f"未知 manifest schemaVersion={manifest['schemaVersion']!r}，见 AKEDatabase#22")
tc = next(v["tableCfgPath"].lstrip("/")
          for v in manifest["versions"] if v["id"] == manifest["latest"])

# 2) 一次性抓 I18n + 职业 + 角色表
i18n = get_json(f"/{tc}/I18nTextTable_CN.json")
prof = get_json(f"/{tc}/CharProfessionTable.json")          # profession(int) → name(text-id)
chars = get_json(f"/{tc}/CharacterTable.json")


def tx(field):
    return i18n.get(str(field["id"]), "") if isinstance(field, dict) else ""


prof_name = {k: tx(v["name"]) for k, v in prof.items()}     # profession 数字 → 职业名

# 3) 组装
for cid, c in chars.items():
    print({
        "id": c["charId"],
        "name": tx(c["name"]),
        "rarity": c["rarity"],
        "profession": prof_name.get(str(c["profession"]), "?"),
        "icon": f"{SPRITES}/charremoteicon/icon_{c['charId']}.png",
    })
```

同理，敌人把 `chars` 换成 `EnemyTable` + 名字从 `EnemyTemplateDisplayInfoTable` 取、图标走 `monstericonbig`；物品用 `ItemTable`、图标走 `itemiconbig/<iconId>.png`，依此类推。

---

## 8. 取历史版本数据（做版本对比）

`manifest["versions"]` 里每个版本都能独立访问。比如取上一游戏版本的奖章，跟当前版本比新增：

```python
def game_minor(version_id):           # "1.4.4@8764515-7" → (1, 4)
    return tuple(map(int, version_id.split("@", 1)[0].split(".")[:2]))

current_minor = game_minor(manifest["latest"])
earlier = [v for v in manifest["versions"] if game_minor(v["id"]) < current_minor]
prev = max(earlier, key=lambda v: (game_minor(v["id"]), v.get("publishedAt") or ""), default=None)
if prev is None:
    raise RuntimeError("manifest 中没有上一游戏版本")

cur_achv = get_json(f"/{tc}/AchievementTable.json")
prev_achv = get_json(f"/{prev['tableCfgPath'].lstrip('/')}/AchievementTable.json")

added = set(cur_achv) - set(prev_achv)   # 新增奖章 id
```

> 同一游戏大版本的多个资源修订（如 `1.4.4@…-5/-6/-7`）数据通常一致，**对比时按前两段（major.minor）跳过它们**，取最接近当前版本的较早 major.minor，再按 `publishedAt` 选构建。

---

## 9. 注意事项

- **直接请求 `data.akedata.wiki`**，不要走站点 `cf.akedata.top/public/CH/...`（该路径为经由 service worker 的预构建数据，不便直接抓取）。
- **I18n 约 17MB 且为文本解析所必需**，每个版本一张，更新不频繁——务必缓存复用，不要每次重复下载。
- **text-id 是大整数（含负数）**，查询 I18n 时需要先执行 `str(id)`，不要用 `int` 当 dict key 直接匹配 JSON 的字符串 key。
- **名称不一定位于“主表”**，例如敌人名称在 `EnemyTemplateDisplayInfoTable`，不在 `EnemyTable`；遇到主表不含 name 时，可检查是否有配套 `Display`/`Template` 表。
- **枚举字段是数字**，`profession`/`rarity`/`weaponType`/`partType` 等需查询对应枚举表或站点约定后转换为可读文本。
- **请求头建议附带 Referer**，部分资源启用了校验，附带 `Referer: https://cf.akedata.top/` 可保证兼容。
- **控制请求频率并做好缓存**，AKEData 是同人项目，抓取应适度并加缓存，不要高频请求；表文件体积较大，建议按版本在本地落盘缓存。

---

## 附：发现新表/新规则的方法

1. 获取**完整表清单**时，从 `tableCfgData.versions` 选择版本并核对根目录。
2. 查找**图标和路径**时，在 `datasets.images.files` 里搜索文件，保留相对路径的大小写。
3. 确认**字段含义**时，读取对应表 JSON 并检查首个 entry 的 key；text-id 字段查 I18n，枚举字段查找配套枚举表。
