# 首次安装

新部署按以下顺序执行。旧部署（`.env` + `configs/`）不要按本页重装，改用 [切换到 v2](cutover.md)。

## 1. Python 与依赖

在项目根目录执行：

| 步骤 | Windows | Linux |
|---|---|---|
| 创建虚拟环境 | `python -m venv .venv` | `python3 -m venv .venv` |
| 安装依赖 | `.venv\Scripts\python.exe -m pip install -r requirements.txt` | `.venv/bin/python -m pip install -r requirements.txt` |

- `requirements.txt` 包含运行所需的全部依赖，含 `vendor/hyw-frontier/` 下两个以可编辑方式安装的包。`requirements-dev.txt` 在此之上仅增加 `pytest` 与 `ruff`，仅开发机需要。
- Windows 也可运行 `scripts\setup.ps1`（创建 `.venv`、升级 pip、安装 `requirements.txt`，并安装出图服务预构建包，见第 3 步）或 `scripts\setup.bat`（流程相同，pip 依次尝试清华、阿里云镜像和默认 PyPI）。两者均不安装浏览器。

## 2. 浏览器

浏览器渲染使用 Playwright 的 Chromium：

```powershell
.venv\Scripts\python.exe -m playwright install chromium        # Windows
.venv/bin/python -m playwright install chromium                # Linux
.venv/bin/python -m playwright install-deps chromium           # Linux 首次，装系统依赖
```

未找到 Playwright 自带的 Chromium 时，程序依次尝试系统中的 Chrome、Edge（`otae_bot/infrastructure/rendering/browser.py`）。

## 3. 出图服务（render-server）

大部分卡片由独立常驻的 Afterglow render-server 出图，需要 **Node.js ≥ 24.4.1**（无需 pnpm 与上游源码）。

```powershell
.venv\Scripts\python.exe scripts\render-server\fetch_render_server.py   # Windows；setup.ps1 / setup.bat 已包含
.venv/bin/python scripts/render-server/fetch_render_server.py            # Linux
```

该脚本下载 `scripts/render-server/bundle.json` 固定的预构建包，校验后解压到 `data/render-server/bin/`。
随后启动 render-server：Windows 双击 `scripts\render-server-start.bat`（开机自启使用 `render-server-task.ps1`），
Linux 见 [出图服务](render_server.md) 的“Linux”一节。默认端口 41770 与 bot 的默认设置一致，无需修改 `entari.yml`。
未启动该服务时 bot 仍可启动，但已迁移的卡片回复“出图服务暂时不可用”。

## 4. 配置文件

```powershell
copy entari.example.yml entari.yml     # Windows；Linux 用 cp
copy .env.example .env
```

- `entari.yml` 存放全部设置，`.env` 只存放密钥。规则与各段含义见 [配置](configuration.md)。
- 至少需修改 `basic.network`（或 `plugins.server`）和 `basic.superusers.qq`。接入方式见 [连接](connections.md)。
- 未填写的密钥不影响启动，相关插件被调用时回复“未配置”。

## 5. 启动

| 方式 | 命令 |
|---|---|
| 直接启动 | `.venv\Scripts\python.exe bot.py` 或 `.venv\Scripts\python.exe -m otae_bot`（同一入口 `otae_bot/launcher.py`） |
| Windows 脚本 | 运行 `scripts\start.bat`，先检查同目录下是否已有 bot 进程，存在则拒绝启动 |
| Windows 热重载 | 运行 `scripts\start-reload.bat`，使用 watchfiles 监视 `bot.py plugins .env entari.yml`，变更后重启 |
| 停止（Windows） | 运行 `scripts\stop.bat`，先向本目录 bot 控制台发送 Ctrl+C 使其执行完 Cleanup（关闭客户端、落盘缓存写入），20 秒内未退出时再强制终止 bot 与 watchfiles 进程 |

工作目录必须是项目根目录，`entari.yml`、`.env`、`data/`、`.runtime/` 均按相对路径查找。生产部署见 [部署](deploy.md)。

## 6. 启动后的文件

- `.runtime/entari.yml` 为启动时从 `entari.yml` 复制的副本，由程序实际加载（Entari 退出时会改写所加载的文件）；不要编辑该副本，修改 `entari.yml` 后重启。
- `.runtime/bot.lock` 为进程锁；第二个实例无法获取锁时，打印 `Another bot-entari instance is already running.` 后退出。锁由操作系统持有，进程结束即释放，残留文件本身不会阻碍启动。
- `.runtime/satori-server/` 仅在 Linux 且声明了 `plugins.server` 时生成（OneBot 接入的 unix socket）。
- 缺少 `entari.yml` 时 `bot.py` 打印 `entari.yml not found in the working directory.` 并退出（返回码 2）。

## 7. 启动核对

正常启动后，日志应包含以下输出：

- `Entari version …`；
- 19 条 `loaded plugin 'plugins.<目录名>'`（`plugins/` 下 19 个插件目录；`entari_plugin_server` 等框架插件另计）；
- 每个账号上线时输出 `account added: …`，随后输出 `[runtime] account <平台>:<账号> is in N groups`（表明已获取群列表）；
- render-server 运行中时输出一条 `[afterglow]` 开头的 INFO（后端、是否预热、字体数），未运行时输出一条 WARNING。

未配置任何连接时会记录警告 `[config] entari.yml declares no connection (basic.network / plugins.server)`。连接失败的排查见 [故障排查](troubleshooting.md)。
