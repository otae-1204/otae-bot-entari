# 故障排查

## 常见问题

| 现象 | 原因与处理 |
|---|---|
| 启动即退出：`entari.yml not found in the working directory.` | 工作目录不正确，或尚未创建 `entari.yml`。见 [首次安装](setup.md)；旧部署运行 `scripts/convert_config.py`（见 [配置](configuration.md)） |
| `Another bot-entari instance is already running.` | 同目录已有实例持有 `.runtime/bot.lock`，Windows 下运行 `scripts\stop.bat`。锁由操作系统持有，进程退出即释放；仅残留 `bot.lock` 文件不会阻碍启动，启动受阻说明仍有运行中的进程（含 watchfiles 启动的子进程） |
| `convert_config.py --apply` / `migrate_platform.py --apply` 拒绝执行，提示锁被占用 | 原因同上，先停止 bot。两个脚本的预演不检查锁 |
| `start.bat` 报 `bot-entari is already running` | 脚本按命令行查找本目录的 `python … bot.py` 与 `watchfiles … bot.py` 进程；先运行 `stop.bat`。若计划任务会将 bot 重新启动，先禁用计划任务 |
| 账号一直不上线、日志反复连接失败 | 使用 `basic.network` 时，检查 `host`/`port`/`path` 是否与对端一致、令牌是否正确、需走 wss 时是否配置了 `secure: true`（Ir 面板需要）。使用 `plugins.server` 时，检查 `endpoint` 端口与 `access_token` 是否同 LLBot 的 OneBot 正向 WebSocket 配置一致。见 [连接](connections.md) |
| `[config] entari.yml declares no connection` | `basic.network` 为空且未声明 `plugins.server` |
| `plugins.server is declared but entari_plugin_server failed to load` | 进程内 OneBot 服务启动失败（依赖缺失、Windows 上 `127.0.0.1:5140` 被占用等），导致 bot 直接退出 |
| 同一条消息触发两次 | 同一个 QQ 号同时使用原生 Satori 与 OneBot 边界接入，删除其中一种 |
| 指令回复“未配置” | 缺少密钥或设置。插件未配置时仍照常加载，被调用时才提示。对照 `entari.example.yml` 补齐 `entari.yml` 与 `.env` 后重启 |
| `[config] <段>.<键> … using the default` | 配置值无法转换，或占位符引用的变量未设置（不带 `:-`），已使用默认值。日志不打印值 |
| 出图失败：`No browser found. Install Chrome/Edge or run: playwright install chromium` | 运行 `python -m playwright install chromium`（Linux 首次再执行 `install-deps chromium`）。程序先查找 Playwright 自带的 Chromium，再查找系统 Chrome、Edge |
| 切换接入方式后群开关、指令统计、订阅“丢失” | 平台名发生变更（`llonebot` ↔ `qq-client`），按旧平台名保存的数据不再命中。停止 bot 并运行 `scripts/migrate_platform.py`，见 [切换到 v2](cutover.md#第-8-步迁移平台名仅切换接入方式时) |
| 推送未送达某个群 | 主动消息由 `deliver` 选择发送账号，仅选取 `guild.list` 中包含该群的在线账号。群内无任何在线的本 bot 账号时记录 `[delivery] no online account can send to group …`。账号刚入群时最多等待一次列表刷新（发送前按需重新获取）。该群关闭对应插件时推送被静默跳过（通过 `/功能 列表` 查看）。在 `otae.accounts` 中配置了 `proactive: false` 的账号（如 QQ 官方机器人）不发送任何主动消息，群或私聊仅存在该账号时记录 `[delivery] dropped a proactive message … takes no proactive messages`（每个账号每 5 分钟一条），指令内的回复不受影响 |
| 私聊推送未送达 | 优先使用记录订阅的账号；该账号不在线时使用同平台最近上线的账号；平台未知时依次尝试所有在线账号。新接入方式下的私聊推送未实测 |

## `Received event for unknown account`

satori-python 1.3.10 起按 `Login.identifier`（含 `adapter` 与 `sn`）识别账号。Satori 规范规定非登录事件中的 `login` 仅携带 `sn`、`user`、`platform`，导致遵守规范的服务端（Ir 面板、LLBot 原生 Satori）发来的事件无法匹配上线时登记的账号，被丢弃并记录该警告。`otae_bot/accounts/event_login.py` 的 `EventLoginEntari` 在同一连接内按平台、用户 ID（和 `sn`）将事件归入对应账号，正常情况下不应再出现；若仍持续出现，说明该连接上无法找到唯一匹配的账号（如同一连接上同一用户 ID 存在多个登录），请记录日志反馈。

## 已知问题

以下已知问题详见对应功能文档：

- `/steamhelp` 无回复或 `/steaminfo @某人` 忽略 @ 提及，见 [steamInfo](../features/steamInfo.md)。
- `/mcsm admin add @某人` 忽略 @ 提及，见 [mcsm](../features/mcsm.md)。
- `/bi` 仅返回数字或 `/pinglist` 昵称列表原样输出，见 [minecraft_plugin](../features/minecraft_plugin.md)。
- `/mod <名字> <数量>` 无法匹配结果，见 [McModQuery](../features/McModQuery.md)。
- 帮助文字中的 `<…>` 被当作 XML 元素解析导致显示不全，见对应功能文档。
