# 发布与部署

## 通过 Git 发布正式版本

发布前按[上线与回滚约定](../development/architecture_conventions.md)准备备份和回滚方案。确认生产目录是 `main` 的 Git 工作树，执行 `git status --short --branch` 检查本地改动。若有未提交的改动或分支已经分叉，先与维护者确认保留方式，暂停更新。

1. 获得发布授权后，将已验证的改动合入 `main` 并推送到 `origin/main`。在本地 `main` 上核对待发布的提交。
2. 为该提交创建新的附注标签。将示例中的 `v2.4.0` 和[更新说明](../features/changelog_plugin.md)替换为本次发布的内容。每个 `-m` 参数写一段，第一段作为标题。确认说明和目标提交后，单独推送这个标签。

   ```sh
   git tag -a v2.4.0 -m "签到提醒" -m "可以分别设置两个游戏的提醒时间。"
   git show --no-patch v2.4.0
   git push origin refs/tags/v2.4.0
   ```

3. 在生产目录中逐步执行以下命令。确认 `git cat-file` 输出 `tag`，两个提交号相同，附注与本次发布说明一致。如果拉取失败或核对结果不符，暂停发布，保留现场。

   ```powershell
   git pull --ff-only --tags origin main
   git cat-file -t v2.4.0
   git rev-parse HEAD
   git rev-parse "v2.4.0^{commit}"
   git show --no-patch v2.4.0
   ```

4. 按现有启动方式重启机器人，参照[启动核对](setup.md)检查运行状态。使用 `/更新日志` 核对说明，并通过超级管理员私聊 `/status` 核对版本号和提交。机器人只在启动时读取标签，单独同步标签后也需要重启。

## 使用脚本复制到新目录

请从普通克隆目录运行 `scripts/deploy.ps1`。脚本使用 robocopy 复制代码，排除 `.git` 目录。新建的副本只能查询历史更新记录。需要读取新版本时，请使用 Git 检出代码。
从旧主线切换的完整步骤见[切换上线](cutover.md)，首次安装见[安装](setup.md)。

> `deploy.ps1` 未在 Windows 上实测。首次使用时先检查预演清单。

### 用法

```powershell
# 预演（默认）：robocopy /L，只列出将复制的文件，不写任何东西
.\scripts\deploy.ps1 -Target C:\Bot\otae-bot-preview

# 确认清单后执行
.\scripts\deploy.ps1 -Target C:\Bot\otae-bot-preview -Apply
```

| 参数 | 作用 |
|---|---|
| `-Target <目录>` | 必填。目标目录；不能是当前检出本身 |
| `-Apply` | 执行实际复制；不指定时仅做预演 |
| `-SkipCheck` | 跳过复制前的 `compileall` 语法检查 |

### 排除范围

- 根目录下的 `data`、`.runtime`、`output`、`archive`、`.venv`、`.git` 在源端与目标端均按完整路径排除，
  既不写入目标目录，也不会删除目标目录中的同名目录。
- 脚本不复制 `entari.yml`、`.env`、`.env.*`（含 `.env.example`）。
- 脚本使用 `/E` 参数复制而不使用 `/MIR`，目标目录中多出的文件予以保留，不做清理。

### 复制之后

复制完成后，在目标目录中执行以下步骤：

1. 运行 `.\scripts\setup.ps1` 创建 `.venv` 并安装 `requirements.txt`，再将出图服务预构建包下载、校验并解压到
   `data\render-server\bin\`（见 [出图服务](render_server.md)）。线上已有 Playwright 浏览器时，
   先将 `playwright` 固定为旧环境中的版本，见 [切换上线](cutover.md)。
2. 准备 `entari.yml` 与 `.env`（见 [配置](configuration.md)）。沿用 v2.0.x 及更早版本的 `entari.yml` 时，删除
   `plugins.eft_helper:` 整段（该插件已在 v2.1.0 移除；不删除仅会在启动时输出一条无害的
   `cannot found plugin 'plugins.eft_helper'` ERROR）。
3. 若 `scripts\render-server\bundle.json` 有变更，依次运行 `render-server-stop.bat` 与 `render-server-start.bat` 重启 render-server。
4. 启动并核对运行状态，见 [安装](setup.md) 的“启动核对”。

不要将 `-Target` 指向正在运行的线上目录：旧线上进程由计划任务中的自动重载器监视
`bot.py plugins utils configs .env entari.yml`，写入文件会触发重启。
