# 出图服务（Afterglow render-server）

仓库内绝大多数卡片由 Afterglow Frame 渲染：插件使用 `afterglow_frame.builders` 组装结构化文档，
交给独立常驻的 render-server（takumi 后端）生成 PNG。render-server 与 LLBot 同样独立运行，不随 bot 启停，
使字体仅解析一次，缓存在 bot 重启与热重载期间保持有效。目前仅 MC Wiki 网页截图（`plugins/McWikiQuery`）、
终末地官网版本日历拼图（`plugins/endfield/calendar/official_draw.py`）、AI 智商雷达卡片（`plugins/radar`）
以及终末地抽卡分析的 `v1` 回退模式仍使用共享 Playwright 浏览器截图。

```text
bot 进程 ── POST /render（文档 + 主题 + 内联图片）──▶ render-server ── 字体、素材缓存、Composite 缓存
         ◀──────────────── image/png ────────────────┘   localRoot = otae-bot 仓库根
```

render-server 的源码仓库（Afterglow-Frame）不公开。部署使用**预构建包**，包含 `dist/` 与一份平铺的
`node_modules`（含 Windows x64、Linux x64、Linux arm64 三个平台的 takumi / resvg 原生模块），
只需安装 Node ≥ 24.4.1，无需 pnpm 与 Afterglow-Frame 源码。未启动 render-server 时 bot 照常启动，
已迁移的卡片回复“出图服务暂时不可用”。

## 组成

| 位置 | 内容 |
|---|---|
| `vendor/wheels/afterglow_frame-*.whl` | Python SDK，`requirements.txt` 固定版本；升级时运行 `python scripts/sync_afterglow_sdk.py` |
| `scripts/render-server/bundle.json` | 固定的预构建包信息，含上游提交、文件名、sha256、下载地址（本仓库 Release `render-server-<提交>`） |
| `scripts/render-server/fetch_render_server.py` | 下载指定预构建包、校验 sha256 并解压到 `data/render-server/bin/<提交>/`；已安装时直接跳过 |
| `scripts/render-server/build_bundle.py` | 供开发机从 Afterglow-Frame 构建预构建包并改写 `bundle.json` |
| `otae_bot/infrastructure/rendering/afterglow.py` | 客户端：`render_png()`、`local_src()`、`data_uri()` / `svg_uri()`、启动探活 |
| `entari.yml` 的 `otae.render` | `url`（默认 `http://127.0.0.1:41770`，留空 = 关闭）、`timeout`、`connect_timeout`；使用默认端口时无需填写 |
| `scripts/render-server/render-server.config.example.json` | render-server 配置模板 |
| `scripts/render-server/render-server.ps1` | 守护、启动、停止、状态 |
| `scripts/render-server/render-server-task.ps1` | 注册 / 注销开机自启的计划任务 |
| `scripts/render-server-{start,stop,status}.bat` | 供双击执行的批处理包装脚本 |
| `data/render-server/` | 预构建包（`bin/`）、实际配置、磁盘素材缓存、日志（不纳入 Git，`deploy.ps1` 不覆盖） |

## 图片传递方式

render-server 不访问网络（`allowHosts: []`），也不读取本机任意路径：

- **仓库内的静态文件**（`assets/…`、`plugins/<名字>/assets/…`）通过 `local_src(路径)` 转换为
  `/plugins/endfield/assets/ui/x.png` 形式的 src，由 render-server 从 `localRoot`（仓库根目录）读取并缓存；
  其他目录（`data/`、`.env`、代码）一律拒绝。
- **远程图片**先经 bot 的素材通道获取字节（熔断、代理回退、整卡截止时间与旧副本回退均在该层处理，见
  [http_asset_lane.md](../development/http_asset_lane.md)），使用 Pillow 缩放到显示尺寸后再传入 `data_uri(字节)`。
- **运行时生成的图片**用 `data_uri()` 内联位图。卡片自身绘制的 SVG 在构建文档的工作线程里调用
  `svg_uri(svg, pixel_ratio=出图倍率)` 转为 PNG，默认倍率为 2。远程 SVG 按缺图处理。

请求体上限为 32 MiB（`bodyLimitBytes`）。单次请求体超过 4 MiB 时 bot 记录一条警告，提示应将远程图片改为
“按内容哈希写入 localRoot 下的镜像目录”。

## 异常处理

`render_png()` 只抛出两种异常：

- `RenderUnavailable` 表示未配置、无法连接（SDK 已退避重试 2 次）、超时或繁忙（503 已按 `Retry-After` 重试），
  向用户回复“出图服务暂时不可用”即可。
- `RenderError` 表示文档被拒绝（400，日志中包含字段路径）、页面过大（413）或服务内部错误，需排查卡片代码。

bot 启动时调用 `GET /health` 探活一次：成功时记录 INFO（后端、是否预热、字体数），失败时仅记录 WARNING，不阻塞启动。

## 安装预构建包

`scripts\setup.ps1`（或 `setup.bat`）安装完 Python 依赖后会自动执行此步，并在未找到 Node 或版本过低时
输出警告。单独执行命令如下：

```powershell
.venv\Scripts\python.exe scripts\render-server\fetch_render_server.py     # Windows
.venv/bin/python scripts/render-server/fetch_render_server.py              # Linux
```

- 按 `bundle.json` 的地址下载（约 31 MiB），校验 sha256 后解压到 `data/render-server/bin/<提交>/`，
  再删除 `bin/` 下其他版本（运行中的旧版本无法删除时留待下次清理）。已安装同一版本时直接返回。
- 遵循系统代理（`HTTPS_PROXY`，Windows 上同时读取系统代理设置）。无法直连 GitHub 下载时，可通过其他途径获取
  Release 中的同名 zip，再执行 `fetch_render_server.py --zip <文件>`，或指定 `--url <镜像地址>`；两种方式均校验 sha256。
- `--print-main` 仅在标准输出打印 `dist/main.js` 的路径（未安装时先安装），供 Linux 启动命令使用。

## Windows 部署

环境前提为 Node ≥ 24.4.1。脚本先在 PATH 中查找 `node`，未找到时依次尝试 `%ProgramFiles%\nodejs`、
`%LOCALAPPDATA%\Programs\nodejs`、nvm 的 `%NVM_SYMLINK%` 和 `C:\Services\node`；均未找到时为
`render-server.ps1` / `render-server-task.ps1` 指定 `-Node <node.exe 的完整路径>`。

1. 运行 `scripts\setup.ps1` 完成**安装**（见上一节）。脚本默认运行 `data\render-server\bin\<bundle.json 的提交>\dist\main.js`。

2. **首次手动验证**时双击 `scripts\render-server-start.bat`（未注册计划任务时在新窗口中守护运行），
   再双击 `scripts\render-server-status.bat`，应显示 `health: {"ok":true,"warm":true,"backend":"takumi",…}`。
   首次运行会从模板生成 `data\render-server\render-server.config.json`，后续修改该文件。

3. 配置**开机自启**时，在管理员 PowerShell 中运行：

   ```powershell
   .\scripts\render-server\render-server-task.ps1            # 注册并立即启动
   .\scripts\render-server\render-server-task.ps1 -Uninstall # 停止并移除
   ```

   计划任务 `otae-render-server` 在开机时触发，以当前用户身份运行（无论是否登录，S4U，不保存密码），
   设为正常优先级（默认优先级 7 会拖慢出图）且不限时长；守护脚本在 node 退出 5 秒后重启进程，守护脚本自身
   异常退出时计划任务每分钟重试。注册时会将 node 的绝对路径写入任务；预构建包版本每次启动时从
   `bundle.json` 读取，升级后无需重新注册。

4. 日常**启停**时，`render-server-stop.bat` 先写入停止标记再终止 node，守护脚本检测到标记即退出且不再重启；
   已注册计划任务时 `render-server-start.bat` 改为启动该任务。bot 的 `start.bat` / `stop.bat` /
   `start-reload.bat` 不影响 render-server。

### 端口

默认端口为 `41770`，仅监听 `127.0.0.1`，bot 的 `otae.render.url` 默认指向该地址，无需在 `entari.yml` 中配置。
**不要使用 49152–65535**，该范围属于 Windows 动态端口段，Hyper-V / WSL2 会成段保留，服务可能无法启动（脚本会拒绝）。
修改端口时须同步修改 `data\render-server\render-server.config.json` 的 `port`，并在 `entari.yml` 的 `otae:`
段添加 `render: {url: "http://127.0.0.1:<端口>"}`。

### 日志

日志目录 `data\render-server\logs\` 在每次启动时生成一对 `render-server-<时间>.out.log` / `.err.log`，守护脚本的启停
与退出码写入 `supervisor.log`，启动失败原因（端口被占用、node 版本过低、预构建包未安装等）也记录在此处。
超过 14 天的日志在下次启动时清理。

## Linux

Linux 下未提供守护脚本，使用 systemd、tmux 等方式自行常驻。在仓库根目录执行：

```sh
.venv/bin/python scripts/render-server/fetch_render_server.py
mkdir -p data/render-server
cp -n scripts/render-server/render-server.config.example.json data/render-server/render-server.config.json
AFTERGLOW_RENDER_CONFIG=$PWD/data/render-server/render-server.config.json \
  node "$(.venv/bin/python scripts/render-server/fetch_render_server.py --print-main)"
```

配置里的路径相对配置文件本身，所以 `localRoot: "../.."` 就是仓库根，工作目录不影响。
预构建包仅包含 glibc 原生模块，不支持 musl（Alpine）。

本地预览卡片可运行 `python -m afterglow_frame.preview card.py -o out.png --url http://127.0.0.1:41770`。

## 升级

当 `bundle.json` 或 SDK wheel 更新时（查看更新日志或 `git log scripts/render-server/bundle.json vendor/wheels`）：

1. 拉取 otae-bot 代码（或运行 `deploy.ps1` 复制到部署目录）；
2. 运行 `scripts\setup.ps1` 安装新 wheel、下载并解压新预构建包、删除旧包；
3. 依次运行 `render-server-stop.bat` 与 `render-server-start.bat`（Linux 下重启对应 node 进程），随后重启 bot。

仅升级 SDK 而 `bundle.json` 未变更时，无需重启 render-server。

## 维护：发布新的预构建包

SDK wheel 和预构建包必须来自同一上游提交。在开发机（Linux，Node ≥ 24.4.1、pnpm、git、uv）上执行：

1. Afterglow-Frame 提交后，运行 `python scripts/sync_afterglow_sdk.py` 构建 wheel，更新 `requirements.txt` / `pyproject.toml`。
2. 运行 `python scripts/render-server/build_bundle.py [--upstream ../Afterglow-Frame]`，从 wheel 版本号（`0.1.0+g<提交>`）
   提取提交，为 Afterglow-Frame 创建临时 worktree（不改动原检出），`pnpm install` 时通过 `supportedArchitectures` 安装
   三个平台的原生模块，构建后执行 `pnpm deploy --prod --legacy`（hoisted，无符号链接），核对依赖版本与
   `pnpm-lock.yaml` 一致，打包为 `output/render-server-bundle/afterglow-render-server-<提交>.zip`（附 `.sha256`），
   并改写 `bundle.json`。`--commit` 只能指定 wheel 对应的提交，否则拒绝。
3. 本地验证时运行 `fetch_render_server.py --zip <zip> --force`，按上文 Linux 命令启动服务并渲染一张卡片。
4. 在本仓库创建 Release，tag 为 `render-server-<提交>`，上传生成的 zip（文件名与 sha256 必须与 `bundle.json` 一致；
   同一提交重新构建的 zip 字节不同，需重传或保持原构建）。
5. 将 wheel、`requirements.txt`、`pyproject.toml`、`bundle.json` 纳入同一提交。

## 附：从源码运行

具备 Afterglow-Frame 访问权限且需调试 render-server 本身时：

```powershell
cd ..\Afterglow-Frame
git checkout <bundle.json 的提交>
pnpm install
pnpm --filter "@afterglow/render-server..." build
```

随后为 `render-server.ps1` / `render-server-task.ps1` 指定 `-Upstream <Afterglow-Frame 目录>`，
脚本将改为运行 `<目录>\apps\render-server\dist\main.js`。Linux 下将上文命令中的 `--print-main` 子命令替换为
`../Afterglow-Frame/apps/render-server/dist/main.js`。
