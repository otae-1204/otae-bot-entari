# 终末地抽卡记录 AKEGF 导入导出方案

状态：已实现（2026-11-24 起草，2026-11-27 补充 v1.2 签名，2026-12-09 按 v1.1 / v1.2 标准落地；现行实现口径见文末“已定（2026-12-09）”，第一至七节保留早期调研与演进记录）。

> 标准现行版本为 v1.1 / v1.2（文档 <https://www.akedata.wiki/?plugin=akegf&id=standard>，原文存于 `docs/features/akegf/`，schema 位于 `plugins/endfield/gacha/akegf/schemas/`）。下文第一至七节按早期 v0.3 整理的字段映射基本沿用，协议差异见第八节，最终上线行为见“已定（2026-12-09）”。


## 一、现状

- 逐抽记录来自官方接口，存于 `endfield.db` 的 `gacha_records`（`plugins/endfield/account/store.py`）。
  生产约 321 个角色、34 万条（2026-11-24）。小黑盒导入只有卡池汇总与六星，不能导出为逐抽格式。
- 已用生产数据试导出一份（910 条），能通过 schema 校验，但有缺项：
  - `gacha_ts` 只有秒（入库时 `_normalize_timestamp` 除以 1000）；
  - 没有赠礼记录（`kind` 全为 `draw`），没有 `name_text`、`gift_reward_label`；
  - 武器的 `pool_type` 为本仓库自填的 `weapon`。

## 二、官方接口实际返回（2026-11-24 只读抓取）

```text
角色: kind, poolId, poolName, poolVersion, nameText, charId, charName, rarity, isFree, isNew, gachaTs, seqId
武器: kind, poolId, poolName, poolVersion, poolType, nameText, weaponId, weaponName, weaponType, rarity, isNew, gachaTs, seqId
```

- `gachaTs` 是毫秒字符串；`poolVersion` 目前为 `null`；武器 `poolType` 为 `normal`；武器池目录同样带 `poolType`。
- 赠礼混在同一列表里，例：
  `{"kind":"gift_operator_token","poolId":"special_1_6_1","poolName":"万物更新","nameText":"祀的信物","gachaTs":"…","seqId":"1435"}`
  ——没有 `charId`，被 `character_records` / `weapon_records` 的过滤（`item.get("charId")` / `weaponId`）丢弃。
- 抓取范围内未见 `giftRewardLabel`；武器赠礼（`gift_weapon_box` / `gift_weapon`）的形状未见样本。

结论：缺项均为入库过滤时丢弃的字段，重新同步可补齐。

## 三、补齐数据

1. **表结构**（`store.py` 迁移，沿用现有 `PRAGMA table_info` + `ALTER TABLE` 写法）
   - `gacha_records` 新增列 `kind TEXT NOT NULL DEFAULT 'draw'`、`name_text TEXT NOT NULL DEFAULT ''`、
     `gacha_ts_ms INTEGER NOT NULL DEFAULT 0`、`gift_reward_label TEXT NOT NULL DEFAULT ''`。
   - `gacha_ts`（秒）保留不变，现有排序、索引、展示均使用该列；导出时取 `gacha_ts_ms or gacha_ts*1000`。
2. **模型与解析**（`GachaRecord`、`client.py` 的 `_character_record` / `_weapon_record`）
   - 移除“必须有 charId/weaponId”的过滤条件，改为必须有 `seqId`；读取 `kind`（缺省 `draw`）、`nameText`、`giftRewardLabel`、毫秒时间。
   - 武器 `pool_type` 改为存储官方 `poolType`；所有以 `pool_type == "weapon"` 判断武器的地方改用 `item_type`（实施前全文搜索确认）。
3. **统计只算抽取**（风险最大的一步）
   - `list_gacha_records` / `count_gacha_records` 目前带 `item_id <> ''`，角色信物这类无 id 的赠礼会被自然排除；
     但赠礼武器可能带 `weaponId`，不能依赖这一巧合。查询显式加 `kind = 'draw'`，另新增 `list_gacha_gifts` 供导出使用。
   - 需核对的读取方包括 `plugins/endfield/gacha/service.py`（保底、间隔、累计奖励、`_build_keepsake_gifts`）、
     `gacha/handlers.py`、`scripts/endfield/aggregate_endfield_gacha_stats.py`、`export_endfield_gacha_history.py`。
   - 界面上现算的信物 / 武库箱保持不变；是否改用官方赠礼记录另议。
4. `insert_gacha_records` 执行**入库去重**时以 `(role_id, server_id, pool_id, seq_id)` 为唯一键，已存在的行改为
   `UPDATE` 补写新列（仅在新列为空时写入），不修改原有字段；赠礼作为新行插入。需确认赠礼与抽取的 `seqId` 不会重号
   （样本里赠礼 1435 位于抽取序列之间，共用同一序列）。
5. **历史回填**由后台任务逐角色执行一次全量同步（复用 `EndfieldGachaService.sync(full=True)`），
   串行执行并在角色间间隔若干秒，记录进度以支持断点续跑；凭据失效的角色跳过并计数，这些角色导出时毫秒补 `000`、无赠礼。
   预计耗时数小时；运行前先使用一个测试角色验证。

## 四、导出

- 导出指令暂定为 `/ef 抽卡导出`（名称待定），导出当前绑定角色（或全部角色，一个 `endfield` 数组元素对应一个角色）。
- 字段映射如下表所示：

| AKEGF | 来源 |
|---|---|
| `info.export_app` / `export_app_version` / `export_timestamp` | `otae-bot` / [更新日志](changelog_plugin.md)中的最新版本号 / 当前毫秒 |
| `region` / `server_id` / `uid` / `lang` | 鹰角为 `cn`，SKPort 为 `global`（global 必填 `server_id`） / `server_id` / `role_id` / `zh-CN` |
| `account_uid` | `binding_uid`，默认不导出（隐私），是否加开关待定 |
| `record_type` | `item_type` 角色→`char`、武器→`weapon` |
| `kind` / `seq_id` / `pool_id` / `pool_name` / `pool_type` | 同名列 |
| `item_id` / `item_name` / `name_text` / `rarity` / `weapon_type` | 同名列；空串省略（schema 要求非空） |
| `gacha_ts` | `gacha_ts_ms`，缺则 `gacha_ts*1000` |
| `is_new`；`is_free` 仅角色 | 同名列（schema 禁止武器带 `is_free`、角色带 `weapon_type`） |
| `gift_reward_label` | 有值才写 |

- 文件通过 `otae_bot.messaging.media.file(data, name)` 经现有出站媒体管线发送；数据库读取放入 `asyncio.to_thread`（守卫 A1）。
- 测试使用 schema 校验导出结果（测试依赖 `jsonschema`，或手写等价校验）。

## 五、导入

- 机器人目前尚未接入**文件接收**能力；获取群文件下载地址需调用 OneBot 专用接口，只能写在 `otae_bot/boundary/`，并需在测试群实测。
  第一版建议只接收私聊文件，或由用户提供公网链接。
- **格式校验**执行 schema 校验并限制文件大小与条数上限；`uid` 必须是发送者已绑定的角色，否则拒收。
- **记录去重**只接受带 `seq_id` 的记录（无 `seq_id` 的编号与后续官方同步无法对齐）；按 `(pool_id, seq_id)` 合并，
  已有官方记录时以官方为准，不覆盖。导入不修改 `sync_states` 同步游标。
- 数据表新增 `source` 列记录**来源标识**（`official` / `import`），导入数据是否计入群统计、排行、`aggregate` 脚本仍需决定
  （导入内容可伪造，建议默认不计入跨用户统计）。
- 导入逻辑对 `kind != draw` 的**赠礼记录**按第三节同样处理，不计入保底统计。

## 六、协议版本（后续会有 v0.4 等）

- **数据库存储内部结构而不直接存协议格式**，补齐数据（第三节）按官方接口字段落库，与 AKEGF 版本无关；
  协议升级只修改转换层，不改动表、不重新回填。
- **转换层按版本分文件**，例如 `plugins/endfield/gacha/akegf/v0_3.py`，每个版本提供一对
  `export(records) -> dict` / `parse(doc) -> records`，配套一份该版本的 schema 文件与样例做测试。
  共用的字段映射集中维护，新版本只编写差异。
- **导出功能**默认输出最新支持的版本；如外部工具尚未适配，指令可带版本参数（如 `/ef 抽卡导出 v0.3`）。
- **导入功能**按 `info.version` 分发到对应解析器；未识别的版本明确拒绝并提示支持的版本，不做猜测。
  旧版本解析器保留，用户持有的旧文件仍能导入。
- **字段扩展保持只增不丢**，新版本若新增字段，先核对官方接口是否已有、本地是否已存；未存的按第三节同样方式加列回填。
  原始返回中暂不使用的字段，补齐时可考虑一并存一列原始 JSON（体积约增加一倍，待定），以免每次协议新增字段都要重新同步。

## 七、工作量与顺序

1. 补齐数据（第三节）需 2～3 天，另加数小时后台回填。
2. 导出（第四节）约半天，可在步骤 1 之前单独实现（缺项按现状输出）。
3. 导入（第五节）需 2～3 天，工作量主要在文件接收与来源区分。

## 八、v1.1 / v1.2 与签名（2026-11-27）

- `vx.1` 无签名，`vx.2` 必须验签；同主版本流水结构相同。v1.2 导入方拒收未签名档案。
- 与 v0.3 的结构差异包括：`list[]` 只有 `kind` 必填，`kind = draw` 时才要求 `pool_id`、`item_name`、`rarity`、`gacha_ts`；
  赠礼可缺星级、时间。国服缺 `server_id` 默认 `"1"`；分组键 `(region, server_id, uid)`，组内按 `(record_type, seq_id)` 去重。
  赠礼 `nameText` 可作 `item_name`；武器赠礼名（如“玉中身”）写 `item_name`，“篆玉赠礼”写 `gift_reward_label`。
- 签名写入 `info.export_provider` + `info.rsa_signature = kid.签名`；对去掉 `rsa_signature` 的整份档案执行 RFC 8785 JCS，
  加前缀 `AKEGF-RSA-PSS-v1\n`，采用 PS256（MGF1-SHA256、盐 32 字节）。`kid` = DER 公钥 SHA-256 的无填充 Base64url。
  验签查询 `https://verify.akedata.wiki/v1/providers/{provider}/keys/{kid}.json`。
- **本仓库提供方标识**为 `export_provider = "otae-bot"`，采用 RSA-3072，kid 为 `-gYGa0h0X4qboVTWZRegcHChK5LCVwBQNZ_YG-jrpTY`：
  - 公钥位于 `docs/features/akegf/otae-bot-public.pem`、`otae-bot-key.json`（公钥目录格式）；签名示例为 `otae-bot-example-signed.json`（使用官方公开示例流水）。
  - 私钥位于开发机 `~/.config/otae-bot/akegf/otae-bot-akegf-private.pem`（0600，不进 Git）。上线签名时部署至生产机并经
    `entari.yml` → `.env` 引用（守卫 R8 要求只在 `otae_bot/config/` 读环境变量）。
  - 参考实现 `docs/features/akegf/akegf_sig.py` 已通过官方 `example-signed.json` + `example-key.json` 验签，并能检出篡改。
    JCS 只实现了无浮点数的 JSON（AKEGF 字段均为整数 / 字符串 / 布尔）。
  - 公钥尚未登记，需向 NagiYume/AKEDatabase 提交 PR（模板见 <https://www.akedata.wiki/?plugin=akegf&id=validator>），
    附上 PEM、签名示例、导入导出支持范围。工具认证要求同时支持所声明版本的导入和导出，且应用内附 AKEGF 首页链接。
- **导入设计相应调整**，标准规定未验证档案（未签名、验签失败、公钥未登记 / 撤销、目录不可用）不得写入持久历史或参与排行；
  `akegf-example` 档案只能用于测试。第五节“导入数据存库”需改为仅验签通过的 v1.2 档案可入库（仍标 `source=import`），
  v1.1 档案只能临时查看。验签需访问外网目录，失败时明确报告原因。

## 已定（2026-12-09）

- **导出带 `account_uid`**（`binding_uid`，即终末地绑定列表里的账号 UID），该字段在标准中为可选项；只有本人能导出，不算隐私问题。
- **导入数据计入群统计和排行**。按标准，能入库的只有验签通过的 v1.2 档案，未验证档案只能当次查看，因此也不会进入统计。
- **导入只接收私聊发来的 JSON 文件**（不收群文件、不收链接）。
- **导出只在私聊执行**，文件含完整抽卡记录，在群聊中发起时直接提示改用私聊。
- **导出实现**（`feat/endfield-akegf-export`）提供 `/ef 抽卡导出 [账号]`，默认全部账号；先增量同步，同步失败仍导出已存记录并注明。
  配置了 `plugins.endfield.akegf_signing_key` 时签成 v1.2，否则输出 v1.1；私钥配置有误时报错，不静默降级。
  转换层位于 `plugins/endfield/gacha/akegf/`（`v1.py` 映射、`signing.py` 签名、`schemas/` 两份 schema）。

- **补齐数据**（`feat/endfield-gacha-complete`）将赠礼、`kind`、`nameText`、`giftRewardLabel`、毫秒时间写入数据库，
  官方原始返回存新表 `gacha_record_raw(record_id → gacha_records.id, raw)`（不在 `gacha_records` 加列，该表常用
  `SELECT *`）；统计、保底经 `list_gacha_records` / `count_gacha_records`，显式只读 `kind = 'draw'`。
  武器 `pool_type` 仍存自填的 `weapon`，导出时省略（官方值在原始返回中）。
- **不执行历史回填**，因官方全量同步只返回近 90 天记录，回填收益不大。已有记录缺的毫秒、赠礼、`nameText` 保持缺省
  （导出时毫秒补 `000`），之后同步进来的记录包含完整字段。`is_free` 从抽卡功能上线起就按官方值写入，旧记录同样可靠。

- **导入实现**（`feat/endfield-akegf-import`）在 `/ef 抽卡导入` 中先选择来源（1. AKEGF 文件，2. 小黑盒），采用与绑定相同的二级选择。
  只接收已签名的 v1.2，未签名 / v1.1 拒收；验签查询公钥目录，对撤销、未登记、目录不可用、签名不符分别回复。
  只导入发送者已绑定角色的分组；已有记录保持不变（新记录标为 `source=import`），官方同步遇到同一条时覆盖并改回 `official`。
- **文件接收实现**由边界层将 OneBot 文件段解析为 `internal:` 地址，读取内容时才调用 `get_private_file_url`；
  插件经 `otae_bot.messaging.media.download` 获取（同进程直接走 Satori 服务的代理，避免 POSIX 上服务只监听
  unix socket 时库自带的 HTTP `download` 无法连接）。官方 QQ 适配器的附件本身即为 http 地址，插件无需分支。

## 待定

- 武器赠礼样本、`giftRewardLabel` 的实际出现位置（以 `gacha_record_raw` 里的真实返回为准）。
- 其他工具导出的抽取若没有 `item_id`，入库但不进抽卡分析（分析靠 `item_id` 取资料）；是否按名字补查，看到真实文件再定。
- 官方 QQ 机器人是否会把用户私聊发来的文件推给机器人，接入后实测。
