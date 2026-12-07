# 出图服务（Afterglow render-server）

卡片图片正在从 Playwright 截图迁到 Afterglow Frame：插件用 `afterglow_frame.builders` 拼出结构化文档，
交给独立常驻的 render-server（takumi 后端）出 PNG。render-server 像 LLBot 一样单独运行，不随 bot 启停：
字体只解析一次，缓存跨 bot 重启、热重载保持热的。迁移期间两条管线并存，没迁的卡仍走 Playwright。

```
bot 进程 ── POST /render（文档 + 主题 + 内联图片）──▶ render-server ── 字体、素材缓存、Composite 缓存
         ◀──────────────── image/png ────────────────┘   localRoot = otae-bot 仓库根
```

render-server 的源码仓库（Afterglow-Frame）不公开。部署用的是**预构建包**：`dist/` 加一份平铺的
`node_modules`（含 Windows x64、Linux x64、Linux arm64 三个平台的 takumi / resvg 原生模块），
只需要 Node ≥ 24.4.1，不需要 pnpm，也不需要 Afterglow-Frame 源码。没有 render-server 时 bot 照常启动，
已迁移的卡回复「出图服务暂时不可用」。

## 组成

| 位置 | 内容 |
|---|---|
| `vendor/wheels/afterglow_frame-*.whl` | Python SDK，`requirements.txt` 固定版本；升级跑 `python scripts/sync_afterglow_sdk.py` |
| `scripts/render-server/bundle.json` | 固定的预构建包：上游提交、文件名、sha256、下载地址（本仓库 Release `render-server-<提交>`） |
| `scripts/render-server/fetch_render_server.py` | 下载固定的包、校验 sha256、解压到 `data/render-server/bin/<提交>/`；已装好时什么也不做 |
| `scripts/render-server/build_bundle.py` | 开发机用：从 Afterglow-Frame 构建预构建包并改写 `bundle.json` |
| `otae_bot/infrastructure/rendering/afterglow.py` | 客户端：`render_png()`、`local_src()`、`data_uri()` / `svg_uri()`、启动探活 |
| `entari.yml` 的 `otae.render` | `url`（默认 `http://127.0.0.1:41770`，留空 = 关闭）、`timeout`、`connect_timeout`；用默认端口时不用写 |
| `scripts/render-server/render-server.config.example.json` | render-server 配置模板 |
| `scripts/render-server/render-server.ps1` | 守护、启动、停止、状态 |
| `scripts/render-server/render-server-task.ps1` | 注册 / 注销开机自启的计划任务 |
| `scripts/render-server-{start,stop,status}.bat` | 双击用的包装 |
| `data/render-server/` | 预构建包（`bin/`）、实际配置、磁盘素材缓存、日志（不进 Git，`deploy.ps1` 不覆盖） |

## 图片怎么交给 render-server

render-server 不联网（`allowHosts: []`），也不读本机任意路径：

- **仓库里的静态文件**（`assets/…`、`plugins/<名字>/assets/…`）：`local_src(路径)` 得到
  `/plugins/endfield/assets/ui/x.png` 这样的 src，render-server 从 `localRoot`（仓库根）读并缓存。
  其他目录（`data/`、`.env`、代码）一律拒绝。
- **远程图**：先用 bot 的素材通道取字节（熔断、代理回退、整卡截止时间、旧副本兜底都在那里，见
  [http_asset_lane.md](../development/http_asset_lane.md)），用 Pillow 缩到显示尺寸，再 `data_uri(字节)`。
- **运行时生成的图**（Pillow 产物、SVG 微图）：`data_uri()` / `svg_uri()`。

请求体上限 32 MiB（`bodyLimitBytes`）。单次请求体超过 4 MiB 时 bot 记一条警告，那是把远程图改成
「按内容哈希写进 localRoot 下的镜像目录」的信号。

## 出错时

`render_png()` 只抛两种异常：

- `RenderUnavailable`：未配置、连不上（SDK 已退避重试 2 次）、超时、忙（503 已按 `Retry-After` 重试）。
  回复用户「出图服务暂时不可用」一类的话即可。
- `RenderError`：文档被拒（400，日志里有字段路径）、页面过大（413）、服务内部错误。这是卡片代码的问题。

bot 启动时 `GET /health` 探活一次：通了记 INFO（后端、是否预热、字体数），不通只记 WARNING，不阻塞启动。

## 安装预构建包

`scripts\setup.ps1`（或 `setup.bat`）装完 Python 依赖后会自动执行这一步，并在找不到 Node 或版本不够时
给出警告。单独执行：

```
.venv\Scripts\python.exe scripts\render-server\fetch_render_server.py     # Windows
.venv/bin/python scripts/render-server/fetch_render_server.py              # Linux
```

- 按 `bundle.json` 的地址下载（约 31 MiB），校验 sha256 后解压到 `data/render-server/bin/<提交>/`，
  再删掉 `bin/` 下其他版本（正在运行的旧版本删不掉时留到下次）。已装好同一版本时直接返回。
- 走系统代理（`HTTPS_PROXY`，Windows 上也读系统代理设置）。GitHub 下载不通时，用别的办法拿到
  Release 里的同名 zip，再 `fetch_render_server.py --zip <文件>`；也可以 `--url <镜像地址>`。两种都照样校验 sha256。
- `--print-main` 只在标准输出打印 `dist/main.js` 的路径（需要时先安装），给 Linux 启动命令用。

## Windows 部署

前提：Node ≥ 24.4.1。脚本先在 PATH 里找 `node`，找不到再试 `%ProgramFiles%\nodejs`、
`%LOCALAPPDATA%\Programs\nodejs`、nvm 的 `%NVM_SYMLINK%` 和 `C:\Services\node`；都不在时给
`render-server.ps1` / `render-server-task.ps1` 加 `-Node <node.exe 的完整路径>`。

1. **安装**：`scripts\setup.ps1`（见上一节）。脚本默认运行 `data\render-server\bin\<bundle.json 的提交>\dist\main.js`。

2. **首次手动试跑**：双击 `scripts\render-server-start.bat`（没装计划任务时它在新窗口里守护运行），
   再双击 `scripts\render-server-status.bat`，应看到 `health: {"ok":true,"warm":true,"backend":"takumi",…}`。
   第一次运行会从模板生成 `data\render-server\render-server.config.json`，之后改这个文件。

3. **开机自启**：管理员 PowerShell 里

   ```powershell
   .\scripts\render-server\render-server-task.ps1            # 注册并立即启动
   .\scripts\render-server\render-server-task.ps1 -Uninstall # 停止并移除
   ```

   计划任务 `otae-render-server`：开机触发，以当前用户身份、不论是否登录都运行（S4U，不保存密码），
   正常优先级（默认的 7 会拖慢出图），不限时长；守护脚本在 node 退出 5 秒后重启它，守护脚本本身
   挂掉时计划任务每分钟重试。注册时会把 node 的绝对路径写进任务；预构建包的版本每次启动时从
   `bundle.json` 读，升级后不用重新注册。

4. **启停**：`render-server-stop.bat` 先写停止标记再结束 node，守护脚本看到标记就退出、不再重启；
   装了计划任务时 `render-server-start.bat` 改为启动该任务。bot 的 `start.bat` / `stop.bat` /
   `start-reload.bat` 不碰 render-server。

### 端口

默认 `41770`，只监听 `127.0.0.1`，bot 的 `otae.render.url` 默认就指向它，`entari.yml` 里不用写。
**不要用 49152–65535**：那是 Windows 动态端口段，Hyper-V / WSL2 会成段保留，服务可能起不来（脚本会拒绝）。
改端口要同时改 `data\render-server\render-server.config.json` 的 `port`，并在 `entari.yml` 的 `otae:`
段加 `render: {url: "http://127.0.0.1:<端口>"}`。

### 日志

`data\render-server\logs\`：每次启动一对 `render-server-<时间>.out.log` / `.err.log`，守护脚本的启停
与退出码在 `supervisor.log`，启动失败的原因（端口被占、node 版本不够、预构建包没装等）也写在这里。
超过 14 天的日志在下次启动时清掉。

## Linux

没有守护脚本，用 systemd、tmux 等自行常驻。在仓库根目录：

```sh
.venv/bin/python scripts/render-server/fetch_render_server.py
mkdir -p data/render-server
cp -n scripts/render-server/render-server.config.example.json data/render-server/render-server.config.json
AFTERGLOW_RENDER_CONFIG=$PWD/data/render-server/render-server.config.json \
  node "$(.venv/bin/python scripts/render-server/fetch_render_server.py --print-main)"
```

配置里的路径相对配置文件本身，所以 `localRoot: "../.."` 就是仓库根，工作目录不影响。
预构建包只带 glibc 的原生模块，musl（Alpine）不行。

卡片预览：`python -m afterglow_frame.preview card.py -o out.png --url http://127.0.0.1:41770`。

## 升级

`bundle.json` 或 SDK wheel 变了（看更新日志或 `git log scripts/render-server/bundle.json vendor/wheels`）时：

1. 拉 otae-bot（或 `deploy.ps1` 复制到部署目录）；
2. `scripts\setup.ps1`：装新 wheel、下载并解压新的预构建包、删旧包；
3. `render-server-stop.bat`，再 `render-server-start.bat`（Linux 重启那个 node 进程），然后重启 bot。

只升级 SDK、`bundle.json` 没变时 render-server 不用重启。

## 维护：发布新的预构建包

SDK wheel 和预构建包必须来自同一个上游提交。在开发机（Linux，Node ≥ 24.4.1、pnpm、git、uv）：

1. Afterglow-Frame 提交后，`python scripts/sync_afterglow_sdk.py`：构建 wheel，改 `requirements.txt` / `pyproject.toml`。
2. `python scripts/render-server/build_bundle.py [--upstream ../Afterglow-Frame]`：从 wheel 版本号（`0.1.0+g<提交>`）
   取提交，对 Afterglow-Frame 建临时 worktree（不动原检出），`pnpm install` 时用 `supportedArchitectures` 装上
   三个平台的原生模块，构建后 `pnpm deploy --prod --legacy`（hoisted，无符号链接），核对依赖版本与
   `pnpm-lock.yaml` 一致，打包成 `output/render-server-bundle/afterglow-render-server-<提交>.zip`（附 `.sha256`），
   并改写 `bundle.json`。`--commit` 只能是 wheel 的那个提交，否则拒绝。
3. 本地验证：`fetch_render_server.py --zip <zip> --force`，按上面的 Linux 命令起服务出一张卡。
4. 在本仓库建 Release，tag `render-server-<提交>`，上传那个 zip（文件名与 sha256 必须和 `bundle.json` 一致；
   同一提交重新构建的 zip 字节不同，要么重传要么不重建）。
5. wheel、`requirements.txt`、`pyproject.toml`、`bundle.json` 放同一个提交。

## 附：从源码运行

有 Afterglow-Frame 访问权限、要调试 render-server 本身时：

```powershell
cd ..\Afterglow-Frame
git checkout <bundle.json 的提交>
pnpm install
pnpm --filter "@afterglow/render-server..." build
```

然后给 `render-server.ps1` / `render-server-task.ps1` 加 `-Upstream <Afterglow-Frame 目录>`，
脚本改为运行 `<目录>\apps\render-server\dist\main.js`。Linux 上把上面命令里的 `--print-main` 那段换成
`../Afterglow-Frame/apps/render-server/dist/main.js`。
