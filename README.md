# otae-bot

本项目是基于 [Entari](https://github.com/ArcletProject/Entari) 与 Satori 的 QQ 机器人。`otae_bot/` 存放启动与共享代码，`plugins/` 下包含 19 个功能插件，运行时数据存放在 `data/`。

面向用户的说明书是通过 `/help` 发送的帮助图片（源文件为 `scripts/help_pages.json`）。全部文档见 [文档索引](docs/index.md)。

## 插件

插件目录名就是插件的键（群功能开关、指令统计与 `/功能` 参数均按目录名索引），不要重命名。

| 目录 | 主要指令 | 文档 |
|---|---|---|
| `arknights` | `/ak 绑定`、`/ak 签到`（别名 `/明日方舟`、`/arknights`） | [明日方舟签到](docs/features/arknights_signin.md) |
| `bilibilibot` | `/bili follow`、`/bili list`；B 站链接预览 | [B 站订阅](docs/features/bilibilibot.md) |
| `changelog` | `/更新日志`（`/更新`、`/changelog`、`/版本`） | [更新日志](docs/features/changelog_plugin.md) |
| `endfield` | `/ef`（`/zmd`、`/终末地`、`/endfield`） | [终末地](docs/features/endfield.md) |
| `forkout` | `/叉出去 @某人`、`/forkrank` | [叉出去](docs/features/forkout.md) |
| `group_manager` | `/功能 列表`、`/功能 关闭 <插件>` | [群内功能管理](docs/features/group_features.md) |
| `help_plugin` | `/help`、`/help <主题>` | [帮助](docs/features/help_plugin.md) |
| `hyw` | `/q <问题>`（`/hyw`、`/何意味`） | [HYW 搜索问答](docs/features/hyw_plugin.md) |
| `McModQuery` | `/mod <模组名>`（`/模组`） | [Minecraft 模组查询](docs/features/McModQuery.md) |
| `McWikiQuery` | `/wiki <内容>` | [MC Wiki](docs/features/McWikiQuery.md) |
| `mcsm` | `/mcsm`、`/mcsm <子命令>` | [MCSM 面板](docs/features/mcsm.md) |
| `minecraft_plugin` | `/ping`、`/pinglist`、`/addserver` | [Minecraft](docs/features/minecraft_plugin.md) |
| `peek` | `/peek [昵称]`（`/窥视`） | [窥视](docs/features/peek.md) |
| `radar` | `/radar`（`/智商雷达`） | [AI 智商雷达](docs/features/radar.md) |
| `request_handler` | 无指令；处理好友与入群请求 | [请求审批](docs/features/request_handler.md) |
| `status` | `/status`（`/状态`） | [运行状态与指令统计](docs/features/status_and_usage_stats.md) |
| `steamInfo` | `/steambind`、`/steaminfo`、`/steamcheck` | [Steam](docs/features/steamInfo.md) |
| `tibo_radar` | `/tibo`（`/雷达`） | [Tibo 雷达](docs/features/tibo_radar.md) |
| `usage_stats` | `/指令统计`（`/统计`、`/stats`） | [运行状态与指令统计](docs/features/status_and_usage_stats.md) |

## 快速开始

详细安装步骤见 [安装](docs/operations/setup.md)。在 Windows 环境下请把 `.venv/bin/python` 替换为 `.venv\Scripts\python.exe`。

运行环境需具备 Python 3 与 **Node.js ≥ 24.4.1**（供出图服务使用，不需要 pnpm）。

1. 创建虚拟环境并安装依赖（Windows 可直接运行 `scripts\setup.ps1`，完成依赖安装与第 2 步下载，不安装浏览器）：

   ```bash
   python3 -m venv .venv
   .venv/bin/python -m pip install -r requirements.txt
   .venv/bin/python -m playwright install chromium
   ```

2. 部署出图服务。大部分卡片由独立常驻的 Afterglow `render-server` 渲染，执行以下命令下载预构建包（不需要下载其源码）并启动：

   ```bash
   .venv/bin/python scripts/render-server/fetch_render_server.py
   ```

   Windows 环境可双击 `scripts\render-server-start.bat` 启动；Linux 环境的启动命令见 [出图服务](docs/operations/render_server.md)。默认端口与 bot 的默认设置一致，无需为此修改 `entari.yml`。
3. 执行 `cp entari.example.yml entari.yml` 生成设置文件，修改连接（`basic.network` 或 `plugins.server`）、管理员（`basic.superusers`）和各插件设置。`entari.yml` 不纳入 Git。
4. 执行 `cp .env.example .env` 生成密钥文件，只填写令牌、API Key、Cookie 与凭据加密密钥，由 `entari.yml` 使用 `"${{ env.名字 :- }}"` 引用，详见 [配置](docs/operations/configuration.md)。
5. 执行 `.venv/bin/python bot.py`（或 `python -m otae_bot`；Windows 环境可使用 `scripts\start.bat`）启动进程。
6. 启动成功后，日志会输出加载 19 个插件、账号上线与 `[afterglow] render-server … backend=takumi`，且没有 `ERROR` 或 `Traceback`。缺少密钥的插件照常加载，被调用时回复“未配置”；`render-server` 未启动时，已迁移的卡片回复“出图服务暂时不可用”。

从旧版（`.env` + `configs/`）升级时不要采用上述全新安装流程，应按 [切换上线](docs/operations/cutover.md) 的步骤执行；旧变量与新配置键的对照、`scripts/convert_config.py` 与 `scripts/migrate_platform.py` 的用法见 [配置](docs/operations/configuration.md) 与 [切换上线](docs/operations/cutover.md)。

## 连接方式

系统支持三种连接方式，且可以同时启用，详见 [连接](docs/operations/connections.md)。

- 原生 Satori 连接配置在 `entari.yml` 的 `basic.network` 段，每个条目对应一条 WebSocket 连接（如 LLBot 的 Satori 服务、Ir 面板）；使用 `wss` 连接时需添加 `secure: true`（连接 Ir 面板时需要）。
- QQ 经 OneBot 11 边界连接配置在 `plugins.server.adapters` 段，由进程内的边界适配器连接 LLBot 的 OneBot 11 WebSocket，内部仍统一使用 Satori。切换为该接入方式后平台名会改变，切换前需要先迁移数据（见 [切换上线](docs/operations/cutover.md)）。
- QQ 官方机器人连接同样配置在 `plugins.server.adapters` 段，由进程内的边界适配器（`otae_bot.boundary.qqbot:QQBotBoundaryAdapter`）连接 QQ 开放平台 WebSocket 网关，按 `otae.accounts` 声明被动回复额度与主动推送限制；多端个人绑定可通过私聊 `/账号关联` 合并。

## 文档

- 运维文档包括 [安装](docs/operations/setup.md)、[配置](docs/operations/configuration.md)、[连接](docs/operations/connections.md)、[出图服务](docs/operations/render_server.md)、[切换上线](docs/operations/cutover.md)、[发布与部署](docs/operations/deploy.md)、[排障](docs/operations/troubleshooting.md) 与 [实测](docs/operations/live_testing.md)。
- 开发文档包括 [架构规范](docs/development/architecture_conventions.md)、[代码结构](docs/development/code_structure.md)、[新增插件](docs/development/adding_a_plugin.md)、[测试](docs/development/testing.md) 与 [中文文档与界面文案规范](docs/development/ux_writing.md)。
- 测试命令、守卫与已知失败用例见 [测试](docs/development/testing.md)；协作约定见 [CLAUDE.md](CLAUDE.md)。

## 分支

- `main` 分支承载 v2 架构（Entari 0.19.4，配置位于 `entari.yml`）。
- `legacy/entari-0.17` 分支保留上一条主线（配置位于 `.env` + `configs/`），只用于回滚与对照。
