# 终末地签到卡片

`/zmd 签到` 与 `/ef 签到` 使用 `plugins/endfield/rendering/cards.py` 的
`draw_attendance_card()`，该函数转调 `plugins/endfield/rendering/attendance.py`，经 Afterglow
render-server 出图（公共外壳 `otae_bot/hypergryph/card_shell.py` 与 `plugins/endfield/rendering/shell.py`，与明日方舟签到卡共用基础布局，设计规范 v0.4；离线定稿位于开发机
`/home/otae/style_audit/out/restyle_v04/A_attendance_r4.png`，不纳入仓库）。卡片保留单账号单面板的结构，以及
昵称、服务器、脱敏 UID、签到状态、奖励名称/数量、当月累签等原有信息。

版式采用精简档表头（小标 `ENDFIELD / SKLAND`，水印 `SIGN-IN`，右侧为生成时间，底线 7px 强调色（规范 §5；定稿图 r4 为 8px，按规范统一））；
每个账号一块白色列表面板，左条 8px `--fill`，不分状态。面板上半部左侧显示昵称与“服务器 · UID”，
右侧显示状态标题（成功为正文色、已签到为次级色、失败为红色）、奖励胶囊或说明文字，最右为
“当月累签”块（无累签数据时不显示）。奖励胶囊自动换行，长名称在胶囊内换行。

奖励图标继续来自 `AttendanceRewardView.icon_url`，通过原有 `_image_data_urls()`
加载并以 data URI 内联（render-server 不访问网络）。卡片只等比显示真实原图，不生成图标、不改色；
获取失败时只显示名称与数量。

图标原图的可见图形普遍偏在画布上方（内容中心约在 y=104/254），直接居中的
是画布而非图形，会显得图标比文字高出一截（issue #16）。内嵌前由 `attendance._fitted_icon` 在线程池中按 alpha 通道
裁剪透明边距，将图形置回正方形画布中心并缩放至 80px（40px 显示尺寸的 2 倍）；处理失败时回退至原图。

卡片最小高度为 430px（成品 2560×860，宽高比约 2.98:1），因为移动端 QQ 的
聊天预览缩略图在宽高比超过约 3:1 时会被裁切，需要点开才能查看完整内容。
多余高度留在卡片下方，多账号卡片高度仍由内容决定，不会虚增。

## 嵌晶玉里程碑

月历 GET 的实际结构（2026-09-28 只读核对 8 个国服账号）：

- `calendar` 为长度 30 的**签到阶梯**，不按日期排列。第 N 项是当月第 N 次签到的奖励，
  每项含 `awardId`、`done`、`available`；`done` 恒为前缀连续，`available` 为下一次可领取的格子。
- `first` 为新人首签奖励（3 项，本月为嵌晶玉 ×120、×90、×90），与月度阶梯无关，卡片不展示。
- `hasToday` 表示今日是否已签到；`currentTs` 为服务端时间戳。

因此“当月累签 N 天”即 `done` 数量，里程碑状态由它直接推出。解析时按
与本次奖励相同的名称规则（`_attendance_rewards`）解析月历每一格的名称，名称为“嵌晶玉”的格子即为
里程碑（2026-09 为第 4 天 ×80、第 12 天 ×80、第 20 天 ×100，合计 260），
不额外发送请求，也不硬编码天数。

每个账号面板底部有一条里程碑轨道：左侧为已领 / 本月合计嵌晶玉，中间为按月历长度
等分的格子（已签深色，已领的里程碑格黄色，未到的里程碑格描边，上方为原始嵌晶玉图标和数量、
下方为天数），
右侧为下一档天数、数量和还需签到天数，全部领完后显示“已全部领取”。
签到失败、月历读取失败或本月无嵌晶玉奖励时不显示该条。单账号卡片仍为 430px 高，
轨道占用原先的下方留白。

## 森空岛奖励核对（2026-09-21）

只读请求 `GET https://zonai.skland.com/web/v1/game/endfield/attendance`，
返回当月 30 天日历、22 个奖励配置，按图标归为 8 类道具。22 个配置的 `name`
均为空，但 `id`、`count`、`icon` 均存在，8 张原图均能成功下载。
这能获得当前月历的完整奖励配置，并非森空岛历年或未来奖励总表。

使用 AKEData `1.5.3@10024360-6` 的
[ItemTable](https://data.akedata.wiki/public/1.5.3/10024360-6/TableCfg/ItemTable.json)、
[I18nTextTable_CN](https://data.akedata.wiki/public/1.5.3/10024360-6/TableCfg/I18nTextTable_CN.json)
核对名称，并人工比对其 `iconId` 原图与森空岛原图。

| 道具 | 当月配置数量 | ItemTable ID | 森空岛原图 |
| --- | --- | --- | --- |
| 中级作战记录 | 2、3、5 | `item_expcard_stage1_mid` | [原图](https://bbs.hycdn.cn/asset/endfield_attendance/921A397E2765462C009B939E0CD92606.png) |
| 初级认知载体 | 5 | `item_expcard_stage2_low` | [原图](https://bbs.hycdn.cn/asset/endfield_attendance/ed34d5a121dbc81da6f6991792ff97f6.png) |
| 高级作战记录 | 2、3、5 | `item_expcard_stage1_high` | [原图](https://bbs.hycdn.cn/asset/endfield_attendance/7f6ce8ae13546508255b89a4d8571fe3.png) |
| 武器检查装置 | 2、3、5 | `item_weapon_expcard_mid` | [原图](https://bbs.hycdn.cn/asset/endfield_attendance/0dea0bc0fd87138df322e8a254a6999f.png) |
| 武器检查套组 | 2、3、5 | `item_weapon_expcard_high` | [原图](https://bbs.hycdn.cn/asset/endfield_attendance/90403112f070c14859d107b530ae5851.png) |
| 协议棱柱 | 2、3、5 | `item_char_skill_level_1_6` | [原图](https://bbs.hycdn.cn/asset/endfield_attendance/0c1e8cf15711a7d59aa7d8786b533cf1.png) |
| 折金票 | 2000、3000 | `item_gold` | [原图](https://bbs.hycdn.cn/asset/endfield_attendance/2a58a0e85f39092433842ccd62324785.png) |
| 嵌晶玉 | 80、90、100、120 | `item_diamond` | [原图](https://bbs.hycdn.cn/asset/endfield_attendance/8ed434a6cdb173c96ed0572115112f93.png) |

公开响应样本保存在 `tests/fixtures/endfield_attendance_rewards.json`，仅保留奖励配置、
日历的 `awardId` 和经核对的预期名称，不含凭据、角色标识、个人签到状态。

### 名称显示与修正

原逻辑读取签到 POST 的 `awardIds`，合并 POST / 月历 GET 的 `resourceInfoMap`，
优先使用有效的 `name` / `itemName` / `resourceName`；缺名称时尝试 6 个已知
AKEData 道具 ID，最终降级为“签到奖励”。当前森空岛使用签到别名和哈希图标 URL，
无法匹配原有 6 个 ID，因此当前这批奖励都会丢失具体名称。

修正后的规则：

1. 本次奖励对象、POST 资源表、GET 月历资源表按此顺序补充信息；选择第一个有效名称。
   空名称、内部 ID、泛称“签到奖励”不会覆盖已有名称，月历数量也不会覆盖本次奖励数量。
2. 缺名称时，按已核实的游戏道具 ID、图标 ID 或森空岛图标文件标识补齐名称。
   8 类道具覆盖本次实查的全部 22 个配置，不依赖签到编号猜测名称。
3. 优先显示接口返回的真实图标 URL；缺 URL 时才使用已知 AKEData 图标原图。
   中级/高级作战记录的道具 ID 与 `iconId` 不同，已分别处理；兼容 `iconUrl`、
   `imageUrl` 等字段，前面的纯图标 ID 不再遮蔽后面的有效 URL。
4. 陌生奖励且无有效名称时仍显示“签到奖励 × 数量”，有原图则继续显示原图。
   未来新增图标需核对后扩充映射，不能保证未知奖励自动获得名称。

程序只遍历本次 POST 的 `awardIds`，不会将整个月历当作本次已领取奖励；解析和卡片绘制
均未对奖励条数作截断，所有奖励自动换行。运行时不新增 AKEData 全表请求或额外签到请求。

## 本地预览

```sh
.venv/bin/python scripts/render/render_endfield_attendance_preview.py [--stress] [--all-rewards]
```

预览依赖 render-server（`otae.render.url`，见 `docs/operations/render_server.md`），生成
`output/attendance-card/` 下的 PNG 与 `validation.json`，不调用签到接口。`mockup` 使用定稿图的
三个账号，可与 `A_attendance_r4.png` 对照；另有单账号、已签到、失败、空列表、
`boundaries`（长昵称 / 长奖励 / 长错误、首尾与相邻里程碑、28 天月、无里程碑、图标获取失败）；
`--stress` 增加 15 账号，`--all-rewards` 增加 8 类道具与 22 个配置两个显示压力场景（名称经正式解析逻辑生成，
仅用于展示验证，不代表单次签到实际可领取全部道具）。

奖励图标按文件名从 `--icon-dir`（默认 `output/attendance-real-icons/`）读取上表的森空岛原图，
缺文件时展示文本降级，不绘制替代图标。
