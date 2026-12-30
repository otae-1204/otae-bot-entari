# 代码结构

本文描述仓库目录布局和各模块的职责。分层规则、依赖方向与守卫见 [架构规范](architecture_conventions.md)；新增插件的写法见 [新增插件](adding_a_plugin.md)，测试运行见 [测试](testing.md)。

## 启动链

| 文件 | 职责 |
|---|---|
| `bot.py` | 启动入口，调用 `otae_bot.launcher.run()` |
| `otae_bot/__main__.py` | 包级入口，支持 `python -m otae_bot` 启动 |
| `otae_bot/launcher.py` | 先调用 `load_config()` 读取 `entari.yml`，再 `import` `application`（插件在 `import` 时即读取配置）；缺少 `entari.yml` 时输出提示并返回状态码 2 |
| `otae_bot/application.py` | 负责应用装配，依次创建 `EventLoginEntari`、在配置含 `plugins: server:` 时加载进程内边界适配器（OneBot 11 或 QQ 官方机器人）、安装全局钩子与跨平台账号关联命令及自动签到调度，并按目录加载全部插件 |
| `otae_bot/lifecycle.py` | 管理单实例锁 `.runtime/bot.lock`，并在退出时释放共享资源 |
| `otae_bot/plugin_registry.py` | 提供 `discover_plugins()`，扫描 `plugins/` 下含 `__init__.py` 的子目录并按名字排序 |

`application.py` 是唯一可以 `import` `otae_bot.boundary` 的非边界模块。

## otae_bot/

| 目录 | 层 | 内容 |
|---|---|---|
| `boundary/` | 边界 | 承载进程内边界接入。`__init__.py` 生成 `entari-plugin-server` 的配置（POSIX 下只创建 unix socket、令牌每次随机）；`onebot11.py` 继承上游 OneBot 11 适配器，只替换对 LLBot 实测有问题的部分；`qqbot.py` 实现 QQ 官方机器人 WebSocket 接入与被动回复额度控制 |
| `pipeline/` | 核心 | 所有事件和订阅器共经的全局钩子，见下节 |
| `delivery/` | 核心 | 提供主动消息唯一出口 `deliver(Target, message)`，负责选择发送账号、应用群开关并返回 `DeliveryResult`（不直接抛异常）；`target.py` 的 `Target` 只封装不透明 ID |
| `accounts/` | 核心 | `runtime.py` 维护在线账号登记（按 platform + self_id）与各账号所在群；`ready.py` 处理 `on_ready` 和后台选号；`event_login.py` 见下文 |
| `identity/` | 核心 | 提供私聊 `/账号关联` 跨平台账号关联（`commands.py`、`registry.py`、`store.py`、`transaction.py`），合并终末地、明日方舟与 Steam 个人绑定并解析主账号身份 |
| `messaging/` | 核心 | `media.py`（`png` / `image` / `file` / `image_file` / `download`，只从字节构造或读取媒体）；`inbound.py` 封装事件取值；`prompts.py` 处理多步对话；`forward.py` 构造合并转发 |
| `scheduling/` | 核心 | `jobs.py` 提供 `timer`，管理定时任务的 ID、重叠跳过、运行统计与关停 |
| `groups/` | 核心 | `features.py` 按账号和群保存插件开关，`PLUGIN_NAMES` 维护插件中文名与别名；`permissions.py` 核验群管理员；`superusers.py` 核验超级管理员；`seen_members.py` 记录各群互动过的成员 ID（供缺少成员列表能力的账号统计本群样本） |
| `hypergryph/` | 核心 | `/ak` 与 `/ef` 共用模块，含双游戏卡片外壳（`card_shell.py`）、森空岛换签协调器（`skland_coordinator.py`）、跨游戏手动与自动签到（`attendance_registry.py`、`attendance_delivery.py`、`auto_signin.py`、`auto_signin_store.py`）、绑定身份合并辅助（`identity.py`）、通行证极验（`captcha.py`）、终末地官方内容分类与推送回执（`endfield_notifications/`） |
| `command_usage/` | 核心 | 负责指令调用统计，由 `recorder.py` 挂载到每个订阅器上记录，由 `store.py` 存入 SQLite，供 `/指令统计` 和 `/status` 读取 |
| `config/` | 基础设施 | `settings.py`（`load_config`、`plugin_settings`、`core_settings`、测试用 `override`）；`model.py` 的 `Settings` 基类；`core.py` 的 `otae:` 段；`root.py` 资源根目录；`paths.py` 旧资源路径常量 |
| `infrastructure/` | 基础设施 | `storage/`（`JsonStore`、`Plugin_Data`）；`http/`（共享 HTTP 客户端 `fetch_json` / `fetch_bytes`、分块压缩只读字典 `CompactJsonDict`、素材通道、磁盘缓存、TLS）；`native/`（服务 AKEData 等大体积只读 JSON 表的零依赖 Rust 顶层扫描排序器 `json_scan.rs` 与纯 Python 回退 `json_scanner.py`）；`rendering/`（Afterglow 客户端 `afterglow.py`、共享浏览器与渲染队列、渲染线程池、帮助卡片与插画外框 `art_frame.py` / `art_card.py` / `art_panel.py`）；`cache.py`、`changelog.py`、`git.py`、`lazy.py`、`loop_watchdog.py`、`recent_alerts.py`、`redaction.py` |

自 satori-python 1.3.10 起，框架改为按 `Login.identifier` 匹配账号，而符合 Satori 规范的服务端在非登录事件里只提供不完整的 `login`，导致事件会被当成未知账号丢弃；`accounts/event_login.py` 中的 `EventLoginEntari` 在同一连接上找回对应账号后再交给原有 `post` 处理。

### pipeline/

| 文件 | 职责 |
|---|---|
| `framework_hooks.py` | 全仓唯一使用框架私有接口的模块，封装 Letoderea 的 `global_propagators`（另有 `current_subscriber`），并在注释中写明缺失的上游公开接口 |
| `feature_gate.py` | 群功能开关，统一作用于指令、监听器和 `deliver` |
| `command_input.py` | 在 Entari 判断命令前缀前整理引用和空白 |
| `quote_fallback.py` | 引用消息无法拉取时降级保留事件派发 |
| `outbound_policy.py` | 在媒体上传管线前按 `otae.accounts` 账号能力执行非白名单链接改写与文件发送门禁 |
| `outbound_media.py` | 每次发送前按账号 `features` 把媒体上传或内联为 `data:`，不带本地路径 |
| `message_log.py` | 对 `[message]` 日志中的手机号、验证码、令牌执行脱敏 |

这些钩子和指令统计都在 `application.create_app()` 里、加载插件之前统一安装一次，之后注册的订阅器（包括热重载的插件）均自动覆盖。

## plugins/

`plugins/` 下共有 19 个目录，每个目录对应一个插件。插件目录名就是数据键（群功能开关、指令统计、`/功能` 参数），不得重命名。

```text
McModQuery  McWikiQuery  arknights  bilibilibot  changelog  endfield  forkout
group_manager  help_plugin  hyw  mcsm  minecraft_plugin  peek  radar
request_handler  status  steamInfo  tibo_radar  usage_stats
```

- 各插件 `__init__.py` 只有 `from .handlers import *`（由 `tests/test_architecture.py` 检查）。
- 已拆出独立 `service.py` 的只有 `bilibilibot`、`endfield`（按子功能各设一个）、`radar`、`tibo_radar`。
- `endfield/` 按功能划分为 `account/`、`announcements/`、`archives/`、`calendar/`、`catalog/`、`encyclopedia/`、`gacha/`、`medals/`、`ownership/`、`providers/`、`rendering/`、`resources/`、`stages/`、`usage/` 等子包。

## 其他目录

| 目录 | 内容 |
|---|---|
| `scripts/` | 根目录包含 `convert_config.py`（旧部署转换）、`migrate_platform.py`、`build_native.py`（构建 `infrastructure/native/` 原生扩展）、`sync_afterglow_sdk.py`、`help_pages.json`、`tibo_help_pages.json` 及 Windows 启停与部署脚本 |
| `scripts/ops/` | 运维工具（`smoke_bilibili_tick.py`、`_probe_dispatch.py`、`_regroup_changelog.py` 等） |
| `scripts/render/` | 出图脚本（`render_help_cards.py`、各类终末地卡片预览） |
| `scripts/preview/` | 卡片预览与回放（雷达、B 站、状态、更新日志等） |
| `scripts/endfield/` | 终末地数据检查、基准、素材提取、抽卡统计导出 |
| `tests/` | `test_*.py`；`support/`（`dispatch.py`、`config.py`、`boundary_guard.py` 等）；`fixtures/`（含守卫基线） |
| `vendor/hyw-frontier/` | 未发布到 PyPI 的 hyw 依赖源码，`requirements.txt` 以可编辑方式安装 |
| `assets/` | 随源码分发的资源，包括图片、字体、音频、文本、`json/`、`sql/` |
| `data/` | 运行时数据，按 `data/<插件目录名>/` 存放，另有 `data/cache/`；不纳入 Git |
| `.runtime/` | 运行时文件，包括 `entari.yml` 的副本（Entari 退出时改写的是该副本）、`bot.lock`、`satori-server/` socket 目录 |
| `docs/` | `development/`、`operations/`、`features/`、`reference/`、`history/`、`adr/` |
| `output/` | 预览与检查脚本的输出；不纳入 Git |
| `archive/` | 已停用代码的归档包，见 `archive/README.md`；不加载、不测试 |
