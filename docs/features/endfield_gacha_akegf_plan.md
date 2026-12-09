# 终末地抽卡记录 AKEGF v0.3 导入导出方案（未实施）

状态：方案，暂不实施（2026-11-24 起草；2026-11-27 补充 v1.2 签名）。

> **2026-11-27 更新：标准已到 v1.1 / v1.2**（文档 <https://www.akedata.wiki/?plugin=akegf&id=standard>，
> 原文存于 `docs/features/akegf/`，schema 在 `plugins/endfield/gacha/akegf/schemas/`）。下文按 v0.3 写的字段映射基本沿用，差异见第八节。


## 一、现状

- 逐抽记录来自官方接口，存于 `endfield.db` 的 `gacha_records`（`plugins/endfield/account/store.py`）。
  生产约 321 个角色、34 万条（2026-11-24）。小黑盒导入只有卡池汇总与六星，不能导出为逐抽格式。
- 已用生产数据试导出一份（910 条），能通过 schema 校验，但有缺项：
  - `gacha_ts` 只有秒（入库时 `_normalize_timestamp` 除以 1000）；
  - 没有赠礼记录（`kind` 全为 `draw`），没有 `name_text`、`gift_reward_label`；
  - 武器的 `pool_type` 是我们自填的 `weapon`。

## 二、官方接口实际返回（2026-11-24 只读抓取）

```
角色: kind, poolId, poolName, poolVersion, nameText, charId, charName, rarity, isFree, isNew, gachaTs, seqId
武器: kind, poolId, poolName, poolVersion, poolType, nameText, weaponId, weaponName, weaponType, rarity, isNew, gachaTs, seqId
```

- `gachaTs` 是毫秒字符串；`poolVersion` 目前为 `null`；武器 `poolType` 为 `normal`；武器池目录同样带 `poolType`。
- 赠礼混在同一列表里，例：
  `{"kind":"gift_operator_token","poolId":"special_1_6_1","poolName":"万物更新","nameText":"祀的信物","gachaTs":"…","seqId":"1435"}`
  ——没有 `charId`，被 `character_records` / `weapon_records` 的过滤（`item.get("charId")` / `weaponId`）丢弃。
- 抓取范围内未见 `giftRewardLabel`；武器赠礼（`gift_weapon_box` / `gift_weapon`）的形状未见样本。

结论：缺项都是我们入库时丢的，重新同步可补回。

## 三、补齐数据

1. **表结构**（`store.py` 迁移，沿用现有 `PRAGMA table_info` + `ALTER TABLE` 写法）
   - `gacha_records` 加列：`kind TEXT NOT NULL DEFAULT 'draw'`、`name_text TEXT NOT NULL DEFAULT ''`、
     `gacha_ts_ms INTEGER NOT NULL DEFAULT 0`、`gift_reward_label TEXT NOT NULL DEFAULT ''`。
   - `gacha_ts`（秒）保留不动，现有排序、索引、展示都用它；导出时 `gacha_ts_ms or gacha_ts*1000`。
2. **模型与解析**（`GachaRecord`、`client.py` 的 `_character_record` / `_weapon_record`）
   - 去掉"必须有 charId/weaponId"的过滤，改为必须有 `seqId`；读取 `kind`（缺省 `draw`）、`nameText`、`giftRewardLabel`、毫秒时间。
   - 武器 `pool_type` 改存官方 `poolType`；所有用 `pool_type == "weapon"` 判断武器的地方改用 `item_type`（实施前全文搜索确认）。
3. **统计只算抽取**（风险最大的一步）
   - `list_gacha_records` / `count_gacha_records` 目前带 `item_id <> ''`，角色信物这类无 id 的赠礼会被自然排除；
     但赠礼武器可能带 `weaponId`，不能依赖这个巧合。显式加 `kind = 'draw'`，另开 `list_gacha_gifts` 供导出用。
   - 需核对的读取方：`plugins/endfield/gacha/service.py`（保底、间隔、累计奖励、`_build_keepsake_gifts`）、
     `gacha/handlers.py`、`scripts/endfield/aggregate_endfield_gacha_stats.py`、`export_endfield_gacha_history.py`。
   - 界面上现算的信物 / 武库箱保持不变；是否改用官方赠礼记录另议。
4. **入库去重**：`insert_gacha_records` 以 `(role_id, server_id, pool_id, seq_id)` 唯一，已存在的行改为
   `UPDATE` 补写新列（仅在新列为空时写），不改原有字段；赠礼作为新行插入。需确认赠礼与抽取的 `seqId` 不会撞号
   （样本里赠礼 1435 位于抽取序列之间，看起来共用一个序列）。
5. **回填**：后台任务逐角色执行一次全量同步（复用 `EndfieldGachaService.sync(full=True)`），
   串行、角色间间隔若干秒，记录进度可断点续跑；凭据失效的角色跳过并计数，这些角色导出时毫秒补 `000`、无赠礼。
   预计数小时；跑前先拿一个测试角色验证。

## 四、导出

- 指令：`/ef 抽卡导出`（名字待定），导出当前绑定角色（或全部角色，一个 `endfield` 数组元素对应一个角色）。
- 字段映射：

| AKEGF | 来源 |
|---|---|
| `info.export_app` / `export_app_version` / `export_timestamp` | `otae-bot` / changelog 最新版本 / 当前毫秒 |
| `region` / `server_id` / `uid` / `lang` | 鹰角为 `cn`，SKPort 为 `global`（global 必填 `server_id`） / `server_id` / `role_id` / `zh-CN` |
| `account_uid` | `binding_uid`，默认不导出（隐私），是否加开关待定 |
| `record_type` | `item_type` 角色→`char`、武器→`weapon` |
| `kind` / `seq_id` / `pool_id` / `pool_name` / `pool_type` | 同名列 |
| `item_id` / `item_name` / `name_text` / `rarity` / `weapon_type` | 同名列；空串省略（schema 要求非空） |
| `gacha_ts` | `gacha_ts_ms`，缺则 `gacha_ts*1000` |
| `is_new`；`is_free` 仅角色 | 同名列（schema 禁止武器带 `is_free`、角色带 `weapon_type`） |
| `gift_reward_label` | 有值才写 |

- 发送：`otae_bot.messaging.media.file(data, name)`，走现有出站媒体管线；读库放 `asyncio.to_thread`（守卫 A1）。
- 测试：用 schema 校验导出结果（测试依赖 `jsonschema`，或手写等价校验）。

## 五、导入

- **收文件**：目前机器人不收文件。群文件下载地址需 OneBot 专用接口，只能写在 `otae_bot/boundary/`，并需测试群实测。
  第一版建议只收私聊文件，或让用户给一个公网链接。
- **校验**：schema 校验、文件大小与条数上限；`uid` 必须是发送者已绑定的角色，否则拒收。
- **去重**：只接受带 `seq_id` 的记录（无 `seq_id` 的编号与日后官方同步对不上）；按 `(pool_id, seq_id)` 合并，
  已有官方记录时以官方为准，不覆盖。导入不改 `sync_states` 同步游标。
- **来源**：加 `source` 列（`official` / `import`），导入数据是否计入群统计、排行、`aggregate` 脚本，需决定
  （导入内容可伪造，建议默认不计入跨用户统计）。
- **赠礼**：`kind != draw` 按第三节同样处理，不进保底统计。

## 六、协议版本（后续会有 v0.4 等）

- **库里存我们自己的结构，不存协议格式**：补齐数据（第三节）按官方接口字段存，和 AKEGF 版本无关；
  协议升级只改转换层，不动表、不重新回填。
- **转换层按版本分文件**：例如 `plugins/endfield/gacha/akegf/v0_3.py`，每个版本一对
  `export(records) -> dict` / `parse(doc) -> records`，加一份该版本的 schema 文件与样例做测试。
  共用的字段映射放在一处，新版本只写差异。
- **导出**：默认写最新支持的版本；如对方工具还没跟上，指令可带版本参数（如 `/ef 抽卡导出 v0.3`）。
- **导入**：按 `info.version` 分发到对应解析器；不认识的版本明确拒绝并提示支持的版本，不猜。
  旧版本的解析器保留，用户手里的旧文件仍能导入。
- **字段只增不丢**：新版本若加字段，先看官方接口是否已有、我们是否已存；没存的按第三节同样方式加列回填。
  原始返回里我们不用的字段，补齐时可考虑一并存一列原始 JSON（体积约增加一倍，待定），以免每次协议新增字段都要重新同步。

## 七、工作量与顺序

1. 补齐数据（第三节）：2～3 天，加数小时后台回填。
2. 导出（第四节）：约半天，可在 1 之前单独做（缺项按现状输出）。
3. 导入（第五节）：2～3 天，主要在收文件与来源区分。

## 八、v1.1 / v1.2 与签名（2026-11-27）

- `vx.1` 无签名，`vx.2` 必须验签；同主版本流水结构相同。v1.2 导入方拒收未签名档案。
- 与 v0.3 的结构差异：`list[]` 只有 `kind` 必填，`kind = draw` 时才要求 `pool_id`、`item_name`、`rarity`、`gacha_ts`；
  赠礼可缺星级、时间。国服缺 `server_id` 默认 `"1"`；分组键 `(region, server_id, uid)`，组内按 `(record_type, seq_id)` 去重。
  赠礼 `nameText` 可作 `item_name`；武器赠礼名（如「玉中身」）写 `item_name`，「篆玉赠礼」写 `gift_reward_label`。
- 签名：`info.export_provider` + `info.rsa_signature = kid.签名`；对去掉 `rsa_signature` 的整份档案做 RFC 8785 JCS，
  前缀 `AKEGF-RSA-PSS-v1\n`，PS256（MGF1-SHA256、盐 32 字节）。`kid` = DER 公钥 SHA-256 的无填充 Base64url。
  验签查 `https://verify.akedata.wiki/v1/providers/{provider}/keys/{kid}.json`。
- **我们的提供方**：`export_provider = "otae-bot"`，RSA-3072，kid `-gYGa0h0X4qboVTWZRegcHChK5LCVwBQNZ_YG-jrpTY`。
  - 公钥：`docs/features/akegf/otae-bot-public.pem`、`otae-bot-key.json`（公钥目录格式）；签名示例 `otae-bot-example-signed.json`（用官方公开示例流水）。
  - 私钥：开发机 `~/.config/otae-bot/akegf/otae-bot-akegf-private.pem`（0600，不进 Git）。上线签名时放生产机并经
    `entari.yml` → `.env` 引用（守卫 R8：只在 `otae_bot/config/` 读环境变量）。
  - 参考实现 `docs/features/akegf/akegf_sig.py`：已通过官方 `example-signed.json` + `example-key.json` 验签，并能检出篡改。
    JCS 只实现了无浮点数的 JSON（AKEGF 字段都是整数 / 字符串 / 布尔）。
  - 尚未登记：向 NagiYume/AKEDatabase 提 PR（模板见 <https://www.akedata.wiki/?plugin=akegf&id=validator>），
    需附 PEM、签名示例、导入导出支持范围。工具认证要求同时支持所声明版本的导入和导出，且应用内附 AKEGF 首页链接。
- **对导入设计的影响**：标准规定未验证档案（未签名、验签失败、公钥未登记 / 撤销、目录不可用）不得写入持久历史或参与排行；
  `akegf-example` 档案只能用于测试。第五节「导入数据存库」需改为：仅验签通过的 v1.2 档案可入库（仍标 `source=import`），
  v1.1 档案只能临时查看。验签需访问外网目录，失败时明确报告原因。

## 已定（2026-12-09）

- **导出带 `account_uid`**（`binding_uid`，即终末地绑定列表里的账号 UID）：标准里是可选项；只有本人能导出，不算隐私问题。
- **导入数据计入群统计和排行**。按标准，能入库的只有验签通过的 v1.2 档案，未验证档案只能当次查看，因此也不会进统计。
- **导入只收私聊里发来的 JSON 文件**（不收群文件、不收链接）。
- **导出只在私聊**：文件含完整抽卡记录，群聊里发起直接提示改私聊。
- **导出实现**（`feat/endfield-akegf-export`）：`/ef 抽卡导出 [账号]`，默认全部账号；先增量同步，同步失败仍导出已存记录并注明。
  配了 `plugins.endfield.akegf_signing_key` 签成 v1.2，否则 v1.1；私钥配置有误时报错，不静默降级。
  转换层 `plugins/endfield/gacha/akegf/`（`v1.py` 映射、`signing.py` 签名、`schemas/` 两份 schema）。

- **补齐数据**（`feat/endfield-gacha-complete`）：赠礼、`kind`、`nameText`、`giftRewardLabel`、毫秒时间入库，
  官方原始返回存新表 `gacha_record_raw(record_id → gacha_records.id, raw)`（不在 `gacha_records` 加列，那张表常用
  `SELECT *`）；统计、保底经 `list_gacha_records` / `count_gacha_records`，显式只读 `kind = 'draw'`。
  武器 `pool_type` 仍存自填的 `weapon`，导出时省略（官方值在原始返回里）。
- **不做历史回填**：官方全量同步只回近 90 天，回填意义不大。已有记录缺的毫秒、赠礼、`nameText` 保持缺省
  （导出时毫秒补 `000`），之后同步进来的记录自然带全。`is_free` 从抽卡功能上线起就按官方值写入，旧记录也可靠。

- **导入实现**（`feat/endfield-akegf-import`）：`/ef 抽卡导入` 先选来源（1. AKEGF 文件，2. 小黑盒），和绑定一样的二级选择。
  只收签名的 v1.2，未签名 / v1.1 拒收；验签查公钥目录，撤销、未登记、目录不可用、签名不符分别回复。
  只导入发送者已绑定角色的分组；已有记录不动（`source=import`），官方同步遇到同一条覆盖并改回 `official`。
- **收文件**：边界层把 OneBot 文件段解成 `internal:` 地址，取内容时才调 `get_private_file_url`；
  插件经 `otae_bot.messaging.media.download` 取回（同进程直接走 Satori 服务的代理，POSIX 上服务只监听
  unix socket，库自带的 HTTP `download` 连不上）。官方 QQ 适配器的附件本来就是 http 地址，插件不用分支。

## 待定

- 武器赠礼样本、`giftRewardLabel` 的实际出现位置（以 `gacha_record_raw` 里的真实返回为准）。
- 其他工具导出的抽取若没有 `item_id`，入库但不进抽卡分析（分析靠 `item_id` 取资料）；是否按名字补查，看到真实文件再定。
- 官方 QQ 机器人是否会把用户私聊发来的文件推给机器人，接入后实测。
