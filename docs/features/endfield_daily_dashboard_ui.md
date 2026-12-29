# 终末地日常仪表盘 UI 优化交接文档

更新时间：2026-11-26（Asia/Shanghai）

本文档记录终末地日常数据卡片的现行 Afterglow 版式、本地图标素材、视图模型数据边界与离线预览方式。

## 1. 功能概述

命令语法为 `/ef 日常 [全部|编号|昵称|UID后四位]`（别名包括 `每日`、`仪表盘`、`实时数据`、`dashboard`、`daily`）。

命令对发送者**每个绑定账号**调用一次森空岛 `GET /api/v1/game/endfield/card/detail`，聚合渲染为一张 PNG，每个账号占一块面板，展示理智（含回满倒计时）、活跃度、每周事务与通行证等级。某个账号查询失败时降级为错误面板，不影响其他账号。默认查询“全部”账号，多账号纵向堆叠；仅查询发送者本人绑定账号，不支持 `@群友`。

## 2. 代码位置与渲染管线

| 位置 | 职责 |
|---|---|
| `plugins/endfield/rendering/daily.py` | 组装日常卡片 `PortableDocument` 并调用 `shell.render()`（1280 逻辑宽、2 倍缩放，成品宽 2560 px） |
| `plugins/endfield/rendering/shell.py` | 公共外壳、表头、左条列表面板与 Pillow 图标预烘焙（`baked_icon_src`） |
| `plugins/endfield/rendering/cards.py` → `draw_daily_dashboard_card(view)` | 渲染转发入口，委托 `rendering.daily.draw_daily_dashboard_card` |
| `plugins/endfield/catalog/models.py` → `DailyAccountView` / `DailyDashboardView` | 纯数据视图模型（字段见 §5） |
| `plugins/endfield/account/detail/service.py` → `build_daily_account_view(...)` | 从 `card/detail` 响应容错提取字段 |
| `plugins/endfield/account/handlers.py` / `plugins/endfield/handlers.py` | 多账号并发查询、错误隔离、出图与发送 |
| `plugins/endfield/catalog/commands.py` → `DASHBOARD_ALIASES` | 命令别名与参数解析 |
| `scripts/render/render_endfield_daily_preview.py` | 离线合成样本预览脚本（需 `render-server`） |
| `tests/test_endfield_daily.py` | 命令解析、视图构建与卡片文档单元测试 |

渲染流程如下：

1. 服务层将各绑定角色的 `card/detail` 响应转换为 `DailyDashboardView`。
2. `daily.py` 通过共享素材通道获取各角色头像（`base.avatarUrl`），使用 Pillow 缩放到显示尺寸并以 `data:` URI 内联，失败时回退为昵称首字方块；本地指标图标与理智背景闪电经 `shell.baked_icon_src` 在 Pillow 中预先完成灰度、压暗与 `-8°` 旋转处理（首次构建后缓存）。
3. 文档交由独立常驻的 Afterglow `render-server`（`otae.render.url`）按 1280 逻辑宽、2 倍像素比渲染为 PNG，全程不启动浏览器、不写临时 HTML 文件。

## 3. 现行视觉实现（v0.4 规范）

版式遵循 [终末地卡片设计规范](endfield_card_design.md) v0.4（早期离线定稿 `/home/otae/style_audit/out/restyle_v04/C_daily_s5.png` 存放在开发机，不纳入仓库）：

- 表头采用深色标准档（小标 `ENDFIELD / SKLAND`、标题“日常数据”、副标题“数据更新 YYYY-MM-DD HH:MM”、右侧“NN 个账号”描边标签、7px 亮黄底线与 `DAILY` 水印）。
- 每个账号占一块白色圆角列表面板，默认带 8px 深灰左条（`--fill`）；当该账号理智已回满时，面板左条改用亮黄强调色（`--accent`），并配实心黄“已回满”小标签提醒处理。
- 正常面板上方展示序号、头像、昵称、“服务器 · UID 脱敏号”与账号等级；下方左侧为理智数据块（大字当前理智、弱化上限、压暗旋转的闪电底纹与回满倒计时文案），右侧依次排列活跃度、每周事务、通行证等级三行进度条。
- 普通未满进度条使用 8px 深灰填充（`--fill`），完成项配勾选图标；未知或无有效上限时展示空轨道并标注“暂无数据”或“数据不全”，不把缺失值绘制成已完成。进度比例钳制在 0–100%，原始数值保持原样展示。
- 查询失败的账号渲染浅红错误块与具体失败原因，长昵称、服务器名与错误文本自动换行；页脚左侧标注“数据来源 · 森空岛”。

## 4. 参考与本地素材

配色与层级参考森空岛 App 面板与终末地游戏内行动手册，采用浅灰网格底、白面板、深灰文字与局部亮黄强调。用户要求使用终末地与森空岛原图标，并明确可直接从最初提供的森空岛截图裁取活跃度（ENDFIELD 徽记）、每周事务（斜线三角）与通行证（P.P. 徽记）三项指标图标，取消早期自绘图标方案。

`assets/image/endfield/daily/` 存放 AKEData 理智背景闪电 PNG 以及上述三枚森空岛截图裁片图标（统一置入 44×44 px 图标框，保留原始轮廓，不重绘；裁剪坐标与来源说明见该目录 `README.md`）。本地图标缺失时回退为单字占位，不发起在线请求。

## 5. 视图模型与数据边界

`DailyDashboardView` 包含 `accounts: list[DailyAccountView]` 与 `generated_at: str`（`"YYYY-MM-DD HH:MM"`）。

`DailyAccountView` 字段全部由 `build_daily_account_view` 从 `card/detail` 提取，缺失字段置为 `None` 并在卡片上显示 `--`，不得编造数值：

| 字段 | 语义 | 来源（`data.detail.*`） |
|---|---|---|
| `nickname` / `uid` / `server_name` | 昵称 / 群聊已脱敏 UID / 本地化服务器名 | `base` / 调用方 / `base.serverName` |
| `avatar_url` | 头像远程 URL（可为空） | `base.avatarUrl` |
| `account_level` | 账号等级 | `base.level` |
| `stamina_current` / `stamina_max` | 理智当前值 / 上限 | `dungeon.curStamina` / `maxStamina` |
| `stamina_recover_text` | `"N 小时 M 分回满"` / `"已回满"` / `""`（无数据） | `dungeon.maxTs` − `currentTs` |
| `daily_current` / `daily_max` | 活跃度当前值 / 上限 | `dailyMission.dailyActivation` / `maxDailyActivation` |
| `weekly_current` / `weekly_max` | 每周事务当前值 / 上限 | `weeklyMission.score` / `total` |
| `bp_level` / `bp_max` | 通行证当前等级 / 上限 | `bpSystem.curLevel` / `maxLevel` |
| `status` / `message` | `"ok"` 或 `"failed"` 及失败原因 | 处理函数捕获填充 |

接口不提供通行证当前经验进度、理智恢复速率与活跃度分档奖励明细，卡片不得虚构这些指标。若后续需要扩展字段（如 `detail.seekSuspicion` 疑案进度或主账号标记），应依次同步 `catalog/models.py`、`account/detail/service.py`、账号处理函数、`rendering/daily.py` 与 `tests/test_endfield_daily.py`。

## 6. 本地预览与测试

离线预览需要 `render-server` 已在 `otae.render.url` 上运行，不读取真实绑定数据库或凭据：

```bash
.venv/bin/python scripts/render/render_endfield_daily_preview.py --stress
# 可选：用本地图片覆盖第一个样本账号的头像
.venv/bin/python scripts/render/render_endfield_daily_preview.py --avatar path/to/avatar.png
```

产物输出至忽略目录 `output/daily-dashboard/`（涵盖定稿同数据 `mockup`、单账号 `single`、多状态 5 账号 `multi`、空列表 `empty`、边界数据 `boundaries`、可选 15 账号压力样例 `stress-15` 及 `validation.json`）。修改代码后运行以下命令验证：

```bash
.venv/bin/python -m pytest -q tests/test_endfield_daily.py tests/test_endfield_account.py tests/test_architecture.py
```
