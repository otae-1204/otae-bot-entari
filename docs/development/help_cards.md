# 帮助图片（/help）生成框架

`/help`、`/help <主题>`、`/ef help`、`/zmd help` 发送的图片全部由同一套框架生成，不再手工制图。维护者修改文案、更换插画或新增主题都只需要修改配置数据，然后重新出图。

| 位置 | 作用 |
| --- | --- |
| `scripts/help_pages.json` | 每个帮助页的标题、分栏、分区、命令和配图 |
| `assets/image/help/art/` | 插画原图和 `gallery.json`（插画登记表） |
| `otae_bot/infrastructure/rendering/art_frame.py` | 同模板卡片共用模块，包含主题 `HelpTheme`、图库、按比例选图、外框 HTML/CSS |
| `otae_bot/infrastructure/rendering/help_cards.py` | 读取上面两份数据，生成帮助页的面板内容、校验排版、写入 spec 哈希 |
| `scripts/render/render_help_cards.py` | 命令行入口，负责出图、校验、写入正式资源、检查是否过期 |
| `otae_bot/infrastructure/rendering/help_runtime.py` | 运行时按比例选插画、出图并缓存到 `data/cache/help-cards/` |
| `otae_bot/infrastructure/rendering/help_images.py` | 比例与可见度的几何计算 |
| `assets/image/help/<file>.png` | 每页的静态回退图（render-server 不可用时使用） |

## 版式

版面由顶部蓝色标题条（可带副标题）与下方卡片组成。卡片背景是插画的模糊版本，左侧半透明磨砂面板排布命令，右侧清晰立绘窗展示同一张插画。卡片宽度固定为 1325 px，高度随内容增长。渲染器对插画只执行等比缩放和裁切，裁切时保持 `focus` 指定的位置落在画面内，不会拉伸变形。

主题参数（宽度、配色、透明度、模糊半径、字体等）集中在 `HelpTheme` 中。

## 插画选择规则

机器人在发送时不再从预渲染好的图片中随机抽取，而是**按页面底板比例实时选图并渲染**：

1. 运行时计算该页底板容器（`.card`）和立绘窗（`.window`）的比例。底板比例由页面渲染高度决定，而版式与具体插画无关，因此直接按已提交主图的高度推算，无需预先试渲染。
2. 程序对 `gallery.json` 里每张插画计算其等比裁切填入立绘窗后保留的可见面积占比（不拉伸）。
3. 立绘窗可见面积是进入候选池的唯一门槛。可见面积不低于 `WINDOW_VISIBILITY_FLOOR`（默认 0.12）的插画进入候选池，发送时等概率随机抽取一张。裁切始终围绕插画的 `focus`，因此人物面部始终保留在画面内。
4. 底板比例不参与淘汰筛选，只用于候选排序（匹配度高的排在前面，保证同一页排序结果稳定）；若整池插画均未达到阈值，算法回退为允许全部插画参与抽取，确保总能发出图片。

因此 `gallery.json` 中的横图与竖图都可服务于所有页面，同一页每次发出的角色配图可以不同。竖图横向铺满宽底板时，因为底板经过模糊处理且由磨砂面板覆盖，即使裁切比例较大也只是放大模糊背景，不影响视觉观感；人物清晰度由右侧立绘窗保障。

## 渲染与缓存

被选中的插画首次发送时现场渲染，结果连同 spec 摘要一起写入 `data/cache/help-cards/<页面>.<插画>.png`；后续命中缓存时直接发送。当文案、插画或主题参数变更导致摘要不匹配时，缓存层会自动重新渲染。渲染请求经 `help_cards.render_page` 发往 Afterglow render-server（见 [render_server.md](../operations/render_server.md)），面板使用 Afterglow 节点构造，插画以 `/assets/image/help/art/…` 路径交由 render-server 从仓库根目录读取，不访问网络，保持在线出图与离线管线一致。写入缓存前只向 PNG 附加 spec 摘要，不再启用 `optimize=True` 重新压缩——该步骤只节省约 6% 体积，却让每张图多耗时近 2 秒。同一张图并发请求时只渲染一次。缓存目录由 `entari.yml` 的 `otae.help_cache_path` 指定。渲染服务不可用时（如 render-server 未启动或报错），处理函数回退发送仓库内的静态回退图。

## 添加插画

1. 将图片放入 `assets/image/help/art/`。建议原图长边不小于 1000 px，画面不要带有文字或水印；竖图最适合立绘窗，横图也可使用，渲染器会围绕焦点裁出人物区域。
2. 在 `assets/image/help/art/gallery.json` 的 `art` 数组中登记：

   ```json
   {"id": "summer", "file": "summer.jpg", "focus": [0.45, 0.25], "credit": "来源说明"}
   ```

   - `id` 字段只能使用字母、数字、`-`、`_`，供页面配置引用插画。
   - `focus` 字段按宽、高比例（0 到 1）标示人物脸部在原图中的位置，立绘窗和背景默认都围绕该坐标裁切。
   - 可选的 `backdrop_focus` 字段用于为背景单独指定裁切位置，例如避开角落的水印或签名。
   - 可选的 `credit` 字段记录来源说明，只用于内部维护，不会绘制到图片上。

新插画登记进 `gallery.json` 后会自动进入所有页面的候选池，无需改动各页面配置，也不必重新出图——发送时由运行时按页面比例挑选并渲染。`gallery.json` 的 `default` 字段指定页面未配置 `art` 时使用的默认插画。

## 页面配置

```json
{
  "id": "endfield",
  "file": "endfield.png",
  "title": "终末地功能说明",
  "subtitle": "/ef 与 /zmd 等价",
  "art": ["okhands"],
  "columns": [
    [
      {
        "heading": "账号管理",
        "access": "国服扫码仅限 QQ 官方机器人",
        "items": [
          {"cmd": "/ef 绑定", "desc": "绑定国服或国际服账号", "badge": "仅私聊"},
          "/ef 账号 [编号]  干员配装与养成总览"
        ],
        "notes": ["[账号] 可填编号、昵称或 UID 后四位"]
      }
    ],
    [ ... 第二栏 ... ]
  ],
  "footnote": "<>必填，[]选填"
}
```

- `columns` 包含几个数组即排成几栏，每栏内的分区自上而下排列。出图脚本会输出每栏高度，分栏高度相差较大时可将分区调整至另一栏。
- 条目可以写成字符串 `"命令  说明"`（中间两个空格），也可以写成对象 `{"cmd", "desc", "badge"}`（同时兼容 `command` / `description` 两个键名）。
- `badge` 是命令右侧的小标签，用于标注“仅私聊”“需绑定”“管理权限”等；`access` 是分区标题旁边的说明。
- `notes` 是分区末尾的备注，`footnote` 是面板右下角的注释，`subtitle` 显示在标题右侧。
- `art` 列表的首张插画用于生成静态回退图 `<file>`，配置一张即可；线上实际发送的插画仍由前述比例规则决定。

新增帮助主题时，还须在 `plugins/help_plugin/handlers.py` 的 `TOPIC_MAP` 里登记别名到文件名的映射。

## 出图

在项目根目录运行以下命令（需要 render-server 已在 `otae.render.url` 上启动）：

```powershell
.venv/Scripts/python.exe scripts/render/render_help_cards.py --stress          # 全部页面出图到 data/help/previews 并校验
.venv/Scripts/python.exe scripts/render/render_help_cards.py --page endfield   # 只出某几页，可重复
.venv/Scripts/python.exe scripts/render/render_help_cards.py --write           # 校验全部通过后写入 assets/image/help
.venv/Scripts/python.exe scripts/render/render_help_cards.py --check           # 不出图，只列出过期、缺失或多余的图片
```

`data/help/previews/` 保存每张图的 PNG 和 `validation.json`，这些预览和校验产物不纳入 Git；通过 `--write` 发布的正式图片位于 `assets/image/help/`。校验器检查出图宽度是否等于主题宽度、高度是否超过 `HelpTheme.max_height`。排版保证文字不会溢出，标题与副标题限制为单行（超长截断加省略号，并限制宽度以避开右侧圆点装饰），面板文字在各自栏宽内换行，注释排在正文之后。

`--stress` 参数会向每页额外附加一个包含超长命令、超长说明和超长备注的测试分区再校验一遍，不会写入正式资源。任何一张图校验失败都不会写入 `assets/`。全量 `--write` 还会清理 `assets/image/help/variants/` 下的历史变体图。

## 过期检测

每张正式图片的 PNG 元数据均写有 `otae-help-digest`，由页面配置、插画登记项、插画文件内容、`HelpTheme` 参数和 `TEMPLATE_VERSION` 共同计算得出。`tests/test_help_cards.py` 会逐张比对摘要，若修改了配置或插画却未重新出图，测试会失败并提示重新运行 `--write`。运行时缓存使用同一个摘要判断是否需要重新渲染。维护者修改 `help_cards.py` 里的面板（`page_panel`）或外框后，要把 `TEMPLATE_VERSION` 加一再重新出图。

## 修改帮助文案时

- 维护者应同步核对实际命令解析（如终末地的 `plugins/endfield/catalog/commands.py`）和文字版回退（`format_help()`）。
- `tests/test_endfield.py` 会检查终末地页包含关键命令，且仅私聊的命令均带有“仅私聊”标签。

## 同模板的其他卡片

外框、主题、图库和选图规则均封装在 `art_frame.py` 中，供 `/help` 与其他采用同一模板的卡片（目前包括 `/更新日志`、`/status`、`/统计`）共用。**插件不要在内部另行复制外框或图库逻辑**，否则更换插画或修改配色时会出现不同步。

- 读取共享图库调用 `art_frame.shared_gallery()`；`gallery.json` 更新后（按文件修改时间判断）所有卡片立即同步看到新插画。
- 筛选候选插画调用 `art_frame.candidates(高度, 图库, 主题)`，立绘窗门槛与 help 相同；高度未知时返回整个图库。对于需要渲染后才得知高度的卡片（如更新日志），渲染器先随机抽取一张出图，测得高度若不符合门槛再重新抽取渲染，见 `plugins/changelog/rendering.py`。
- 常规卡片渲染一般直接调用 `art_card.render_card(ArtCard(标题, 副标题, panel=面板节点))`，由其统一处理套用外框、随机选图和按高度重选，见 `docs/features/status_and_usage_stats.md`。
- 构造底层外框调用 `art_frame.frame_document(标题, 副标题, 插画, 面板节点, 主题, min_card_height=…)` 生成 Afterglow 文档，配合主题 `art_frame.afterglow_theme()`（`art_theme.json`）与 `afterglow_profile()` 经 render-server 出图。
- 面板内容使用 Afterglow 节点编写，常用部件位于 `art_panel.py`（统计条、小节标题、状态行与徽标、标签、计量条、SVG 柱状图、双栏、页脚）；行高计算调用 `art_panel.line_height(像素, 字号)`，渲染器会把每行行高向上取整。
