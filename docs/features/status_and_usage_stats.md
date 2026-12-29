# 运行状态与指令统计

两张卡片均采用 help 同款外框和插画图库，由 `otae_bot/infrastructure/rendering/art_card.py` 渲染。

| 命令 | 插件 | 说明 |
| --- | --- | --- |
| `/status`、`/状态` | `plugins/status` | Bot 运行状态。群聊返回公开版；**仅超级管理员私聊**返回详细版 |
| `/指令统计`、`/统计`、`/stats` | `plugins/usage_stats` | 指令调用统计，默认本群近 7 天；私聊默认全局 |

## `/统计` 的参数

参数不限顺序，可自由组合：

| 参数 | 含义 |
| --- | --- |
| `全局`（`全部`、`global`、`all`） | 所有群和私聊合计，所有用户均可查询 |
| `30天`、`30d`、`30` | 统计天数，1–90，默认 7 |
| 插件名或别名（`终末地`、`q`、`radar`…） | 仅统计该插件 |

卡片展示总调用、活跃用户、日均、成功率、指令排行前 10（次数、占比、平均耗时、较上一期）、
按插件占比、每日调用、星期 × 小时热力图及用户排行。本群模式下用户排行为“最常用的群友”，
全局模式下为“使用量最高的用户”，显示最近一次记录的 QQ 昵称；未记录到昵称时仅显示 QQ 号。

## `/status` 的公开版与详细版

| 内容 | 公开版 | 详细版 |
| --- | --- | --- |
| 今日指令、平均出图、成功率、插件数 | ✓ | ✓ |
| QQ 连接、图片渲染排队、响应延迟 | ✓（仅显示在线账号数量） | ✓（账号、群数、服务地址、渲染并发） |
| CPU、内存、磁盘 | ✓ | ✓，另有 bot 进程内存、缓存目录大小 |
| 今日按小时指令与最常用指令 | ✓ | ✓ |
| 插件列表 | 只列登记过中文名的功能插件 | 全部，管理插件标黄 |
| 后台任务（定时任务的周期、上次结果、错误） | ✗ | ✓ |
| 最近告警（最近 5 条 WARNING 及以上，只取首行，手机号打码） | ✗ | ✓ |
| 机器人版本号 | ✓ | ✓ |
| 分支与提交、Python、框架版本、启动时间 | ✗ | ✓ |

管理插件指 `group_features.PROTECTED_PLUGINS` 加上 `peek`，见 `plugins/status/collect.py` 的 `ADMIN_PLUGINS`。
超级管理员在群聊中发送 `/status` 时同样仅返回公开版。

核对发布结果时，使用超级管理员账号私聊发送 `/status`。版本号应与 [`/更新日志`](changelog_plugin.md) 一致，“代码”一栏显示当前分支和提交。

## 指令记录机制

`otae_bot/command_usage/recorder.py` 为每个插件订阅者挂载 `CommandUsageRecorder`（安装方式与
`feature_gate.GroupFeatureGate` 相同，由 `framework_hooks.attach_to_every_subscriber` 在加载插件前注册一次，
后续注册的订阅者与热重载的插件会自动挂载）：

- 记录器排在 Entari 的 Alconna 解析（优先级 70）之后，仅在上下文存在 `alc_result`（即指令匹配成功）时记录。
  B 站链接预览、私聊对话等消息监听不含 `alc_result`，不计入统计；本群已关闭的插件在开关检查阶段即被拦截，也不计入。
- 处理函数大多以 `session.stop()` 结束，该调用会抛出 `STOP`，letoderea 因此跳过“执行后”钩子。记录器改为在执行前
  向订阅者的退出栈注册回调：正常返回和 `STOP` 记为成功，其他异常记为失败，取消操作不记录。
- **只存指令头和登记过的子命令词，不存参数。** 插件通过 `describe_command(names, display=..., subcommands=..., default_sub=...)`
  登记显示名和子命令表；第一个参数不在表中时记为 `default_sub`（终末地为“资料查询”），绝不原样落库。
  目前完成登记的有终末地（`/ef`）、明日方舟（`/ak`）和跨平台账号关联（`/账号关联`），其余指令按 Alconna 主名显示。
- 记录先缓存在内存中，每 5 秒（或累计满 200 条）在线程中批量写入 `data/command_usage/usage.sqlite3`，
  写入失败仅记录日志，不影响指令执行。原始记录保留 90 天，每天清理一次。

运行状态使用的其他数据同样取自本进程：事件循环延迟（`loop_watchdog.loop_lag_snapshot`）、Afterglow 出图服务与浏览器队列及当日两条出图管线合计耗时
（`afterglow.render_queue_snapshot`、`browser.browser_queue_snapshot`、`render_stats.render_timing_snapshot`）、定时任务结果（`timer.snapshot()`）、最近告警（`recent_alerts`），
CPU / 内存 / 磁盘通过 `psutil` 和 `shutil.disk_usage` 读取，不发起网络请求。

## 预览

```bash
python scripts/preview/preview_usage_stats.py    # 合成数据：本群 7 天、全局 30 天、单插件、空数据
python scripts/preview/preview_status.py         # 本机真实采集 + 合成的今日指令、任务与告警：公开版、详细版
```

预览图片输出至 `output/usage-stats/` 和 `output/status/`，脚本不连接 QQ，也不读写 `data/` 下的真实统计库。
