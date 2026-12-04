# 出图服务（Afterglow render-server）

卡片图片正在从 Playwright 截图迁到 [Afterglow Frame](https://github.com/otae-1204/Afterglow-Frame)：
插件用 `afterglow_frame.builders` 拼出结构化文档，交给独立常驻的 render-server（takumi 后端）
出 PNG。render-server 像 LLBot 一样单独运行，不随 bot 启停：字体只解析一次，缓存跨 bot 重启、
热重载保持热的。迁移期间两条管线并存，没迁的卡仍走 Playwright。

```
bot 进程 ── POST /render（文档 + 主题 + 内联图片）──▶ render-server ── 字体、素材缓存、Composite 缓存
         ◀──────────────── image/png ────────────────┘   localRoot = otae-bot 仓库根
```

## 组成

| 位置 | 内容 |
|---|---|
| `vendor/wheels/afterglow_frame-*.whl` | Python SDK，`requirements.txt` 固定版本；升级跑 `python scripts/sync_afterglow_sdk.py` |
| `otae_bot/infrastructure/rendering/afterglow.py` | 客户端：`render_png()`、`local_src()`、`data_uri()` / `svg_uri()`、启动探活 |
| `entari.yml` 的 `otae.render` | `url`（默认 `http://127.0.0.1:41770`，留空 = 关闭）、`timeout`、`connect_timeout` |
| `scripts/render-server/render-server.config.example.json` | render-server 配置模板 |
| `scripts/render-server/render-server.ps1` | 守护、启动、停止、状态 |
| `scripts/render-server/render-server-task.ps1` | 注册 / 注销开机自启的计划任务 |
| `scripts/render-server-{start,stop,status}.bat` | 双击用的包装 |
| `data/render-server/` | 实际配置、磁盘素材缓存、日志（不进 Git，`deploy.ps1` 不覆盖） |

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

## Windows 部署

前提：Node ≥ 24.4.1，pnpm。脚本先在 PATH 里找 `node`，找不到再试 `%ProgramFiles%\nodejs`、
`%LOCALAPPDATA%\Programs\nodejs`、nvm 的 `%NVM_SYMLINK%` 和 `C:\Services\node`；都不在时给
`render-server.ps1` / `render-server-task.ps1` 加 `-Node <node.exe 的完整路径>`。

1. **构建 render-server**：在 otae-bot 同级目录放一份 Afterglow-Frame（默认找 `..\Afterglow-Frame`，
   其他位置用 `-Upstream` 指定），切到与 `vendor/wheels` 里 SDK 相同的提交（wheel 版本号 `+g` 后面那段）：

   ```powershell
   git checkout <提交>
   pnpm install
   pnpm --filter "@afterglow/render-server..." build
   ```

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
   挂掉时计划任务每分钟重试。注册时会把 node 和 Afterglow-Frame 的绝对路径写进任务。

4. **启停**：`render-server-stop.bat` 先写停止标记再结束 node，守护脚本看到标记就退出、不再重启；
   装了计划任务时 `render-server-start.bat` 改为启动该任务。bot 的 `start.bat` / `stop.bat` /
   `start-reload.bat` 不碰 render-server。

### 端口

默认 `41770`，只监听 `127.0.0.1`。**不要用 49152–65535**：那是 Windows 动态端口段，Hyper-V / WSL2
会成段保留，服务可能起不来（脚本会拒绝）。改端口要同时改 `data\render-server\render-server.config.json`
的 `port` 和 `entari.yml` 的 `otae.render.url`。

### 日志

`data\render-server\logs\`：每次启动一对 `render-server-<时间>.out.log` / `.err.log`，守护脚本的启停
与退出码在 `supervisor.log`，启动失败的原因（端口被占、node 版本不够等）也写在这里。超过 14 天的日志
在下次启动时清掉。

## 升级

1. 上游改完并提交后，在开发机 `python scripts/sync_afterglow_sdk.py`，提交 `vendor/wheels/`、
   `requirements.txt`、`pyproject.toml` 的变化。
2. 部署机：拉 otae-bot，`scripts\setup.ps1`（装新 wheel）；Afterglow-Frame 切到同一提交并重新构建；
   `render-server-stop.bat` 后 `render-server-start.bat`。只升级 SDK、协议没变时 render-server 可以不重启。

## Linux 开发机

```sh
mkdir -p data/render-server
cp scripts/render-server/render-server.config.example.json data/render-server/render-server.config.json
AFTERGLOW_RENDER_CONFIG=$PWD/data/render-server/render-server.config.json \
  node ../Afterglow-Frame/apps/render-server/dist/main.js
```

卡片预览：`python -m afterglow_frame.preview card.py -o out.png --url http://127.0.0.1:41770`。
