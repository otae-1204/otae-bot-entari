# B 站视频与直播卡片

卡片渲染位于 `plugins/bilibilibot/rendering/`，经 Afterglow Frame 的 render-server 出图（见 [../operations/render_server.md](../operations/render_server.md)）；订阅推送与群消息链接预览共用同一套布局。

![视频、开播、下播卡片](../images/bilibili-cards-sakura.png)

上图由预览脚本生成，封面取自仓库内的 `docs/images/bilibili-cards-video-cover.jpg` 和 `docs/images/bilibili-cards-live-cover.jpg`，主播昵称、标题、开播时间与“2 小时 18 分钟”时长都是演示数据。

卡片布局改动后请重新生成该图，而不是手工编辑：

```sh
.venv/bin/python scripts/preview/preview_bilibili_cards.py --write-doc-figure
```

`tests/test_bilibili_card_rendering.py` 会在 render-server 可达时逐像素校验本图与脚本输出一致；render-server 升级导致像素变化时同样重新生成。

## 模块

| 文件 | 内容 |
| --- | --- |
| `cards.py` | 文档构建 `bili_card_document`、出图 `render_bili_card` / `draw_bili_card` |
| `assets.py` | 取图（共享素材通道 `fetch_many_resilient`，整卡 8 秒预算）与 Pillow 缩放、嵌成 data URI |
| `text.py` | 标题去重、段落、话题 / @ / 【】 高亮、时间与时长文案 |
| `palette.py` | 状态配色与 SVG 图标 |
| `fallback.py` | 出图失败时的文字推送 `card_text` |
| `bili_theme.json` | 主题；字体为 render-server 已注册的 HarmonyOS Sans SC 400 / 500 / 700 |

## 展示规则

- 画布为 880 逻辑宽、2 倍像素。外圈 18 px 浅樱粉渐变（下播、未开播为冷灰），内部为圆角 20 的白卡；顶栏是同心圆角 13 的状态条：4 px 状态色竖条、46 px 状态图标、32 px 状态字，右侧小电视与“BILIBILI”。
- 状态由 `card_type` 决定，不读取旧的 `badge`。顶栏胶囊仅展示真实数据：开播卡显示开播时间，下播卡显示本场时长。
- 单图（视频、直播、单图动态）完整保留四边：等比缩放、contain 加 6 px 衬底，不裁切、不圆角遮罩、不叠字；高度限制在 220–500 px，竖图、极宽图两侧或上下补衬底。有封面地址但取图失败或图片损坏时显示“封面暂不可用”；纯文字动态没有封面地址，不占封面位。头像获取失败时显示名字首字。
- 多图动态按 2 / 4 张两列，3、5–9 张三列排布，格内居中裁切；超过 9 张时第 9 格压暗显示“+N”，底栏显示“共 N 张图”。单格取图失败时显示占位格。
- 标题只显示真正的标题：空标题、“发布了新动态”、截自正文首行的前缀（动态映射在没有标题时取首行前 40 字）均隐藏。正文保留换行与一个空行分段；纯文字动态最多约 700 字 / 16 段（21 px），其他动态正文 360–520 字。`#话题#` 与 `@某人` 使用 #0095C8，`【…】` 加粗。
- 非转发、无附加条目的纯文字动态置于浅粉信纸上（左侧 4 px 粉条）。转发动态将转发评论置于白底，下方另起引用卡，依次展示 @原作者、类型标签（投稿视频 / 专栏 / 直播 / 原动态……）、标题、正文、原封面；原动态已删除时显示灰色“原动态已失效或作者已删除”。改版前入队的卡片将原文拼在 `description` 的 `// 转发：` 之后，渲染时同样拆分为引用卡。
- 附加条目包括直播预约（粉色、铃铛）、投票（蓝色；动态流里通常不带选项，携带时才列出）、通用卡片 / 商品 / 附带视频（浅色条）。

| 数据类型 | 顶部标识 | 图标 | 来源 |
| --- | --- | --- | --- |
| `video` | 视频 | 播放三角 | 视频订阅、视频链接预览 |
| `live_on` | 已开播 | 声波条 | 开播订阅通知、正在直播的房间预览 |
| `live_off` | 已下播 | 停止方块 | 订阅轮询检测到开播→未开播 |
| `live_idle` | 未开播 | 暂停双线 | 未开播房间的链接预览 |
| `dynamic` | 动态 | 对话框 | 动态订阅、动态链接预览 |

## 动态数据

`BiliCard` 在原有字段之外新增以下字段（均有默认值，旧版本写入 outbox 的 `card_json` 仍可读取）：

- `image_urls` / `image_count` 记录 Opus 与图片动态的配图（最多 9 张）和原始总张数；
- `forward`（`BiliForward`）记录被转发的原动态，`deleted` 表示已失效；
- `attachment`（`BiliAttachment`）支持 `ADDITIONAL_TYPE_RESERVE` / `VOTE` / `COMMON` / `GOODS`，以及有主体内容时附带的 `UGC` 视频。

直播推荐动态（只订阅了动态、未订阅直播时才会推送）读取直播间标题与封面；番剧、音频、通用卡片、直播、合集、课程分享补充标题与封面，链接仍指向动态本身。

## 出图失败

render-server 不可用（`RenderUnavailable`）时该条推送 30 秒后重试一次；仍失败，或卡片本身被拒（`RenderError`）时，改为发送同内容的文字：状态与作者、标题、正文摘要、转发原文、附加条目、链接。开播卡的文字版已带链接，不再另发链接消息。同一事件的其他接收方 20 秒内复用失败结果，不再逐个等待出图服务。

## 下播时长

- 直播期间读取当前 `get_info` 响应的 `live_time`，按北京时间（UTC+8）解析为开播时间。中途订阅也使用接口开播时间，不从订阅时刻起算。
- 在现有 `targets` 记录中保存 `live_started_at` 和 `live_last_seen_at`；旧数据库自动加列，保留原有订阅，bot 重启后可继续使用记录。开播卡附带开播时间，顶栏显示“开播于 HH:MM”（非当天时附带日期）。
- 检测到下播时，用本次检测时间减去开播时间，顶栏显示“本次直播约 2 小时 18 分钟”。不足一分钟时显示“本次直播不足 1 分钟”，超过一天仍累计为小时。
- 由于沿用每分钟轮询，结果是估算值，存在轮询、网络与调度延迟。没有可靠开播时间、时间异常，或距离上次确认仍在直播超过 180 秒时，显示“本次直播时长未知”。
- 直播中的 API 开始时间偶尔缺失时，只在 180 秒内存在有效直播记录的情况下保留旧值；长时间断联后需重新取得接口时间。接口返回新的开播时间时改用新场次时间，下播后清空当前场次记录。

开播订阅通知按顺序发送两条消息：卡片、独立纯文本直播间链接，群聊和私聊都能直接点击。两条消息共用接收方发送顺序，避免多个主播同时开播时图文链接交错；下播、视频和动态通知仅发送卡片。

## 本地预览

在项目根目录运行，不启动 bot、不访问 B 站、不发送群消息，需要 render-server：

```sh
.venv/bin/python scripts/preview/preview_bilibili_cards.py
.venv/bin/python scripts/preview/preview_bilibili_cards.py --only video,images_12
```

预览结果输出至 `output/bilibili-cards/`（不纳入 Git），每个用例生成一张原尺寸 PNG，并生成并排缩放至 1 倍的对照板：

- `board_media` 包含视频 / 已开播 / 已下播；
- `board_dynamic` 包含纯文字动态 / 转发 / 单图 Opus；
- `board_multi_image` 包含 4 张、12 张（九宫格 +3）；
- `board_special` 包含转发投稿视频 / 直播预约 / 投票；
- `board_edge_*` 包含封面失败、竖图、超宽图、长标题，未开播与时长未知，1 / 2 / 3 / 9 / 12 张（含取图失败格），超长正文、转发已删除、旧版转发文本、商品条。

时间按北京时间显示，与开发机时区无关。

## 验证

```sh
.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_bilibili_card_rendering.py tests/test_bilibili_card_fields.py tests/test_bilibili_notifier.py tests/test_bilibili_notifications.py
```
