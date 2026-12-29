# 更新日志插件（plugins/changelog）

输入 `/更新日志` 查看最新版本的更新说明。出图失败或第一张图片发送失败时，机器人会改发文字。

## 命令

| 输入 | 行为 |
| --- | --- |
| `/更新日志` | 最新一个版本的详情卡 |
| `/更新日志 列表 [页码]` | 全部版本目录，每页 12 个 |
| `/更新日志 <版本号>` | 指定版本详情，支持前缀（`v1.14`、`1.14`） |
| `/更新日志 <序号>` | 按目录序号取版本，`1` 即最新 |
| `/更新日志 <关键词>` | 在版本号、日期、标题、概括、标签与每条更新正文里检索 |
| `/更新日志 统计` | 版本数、更新条数、各类更新的条数和历史提交数 |
| `/更新日志 帮助` | 命令说明卡 |

也可以使用 `/更新`、`/changelog` 或 `/版本`。例如，输入 `/更新日志 2026-09` 可查询当月的更新。

## 编写发布说明

正式发布时，按[发布与部署](../operations/deploy.md)创建 `vX.Y.Z` 格式的 Git 附注标签。首个新版本的版本号应高于 `v2.3.0`。首行写标题，正文每个非空行写一条更新，直接说明用户可以执行的操作或行为变化。下面是一份示例。

```text
签到提醒
可以分别设置两个游戏的提醒时间。
关闭提醒后，自动签到仍会按原计划执行。
```

只有一行时，标题计为一条更新。新版本按标签日期查询，统计时归入“更新”。提交数和提交日期只统计截至 `v2.3.0` 的历史记录。请保留 `plugins/changelog/changelog.json` 中的历史说明，同名版本只显示这份记录。

## 核对版本

机器人启动时读取当前提交及其祖先上的本地附注标签，按版本号从大到小排列。`/status` 和终末地抽卡导出使用相同的最新版本号。

如果版本未更新，请按[发布步骤](../operations/deploy.md)核对本地标签的类型、说明和目标提交，确认同步后已重启机器人。轻量标签、其他分支独有的标签和空附注均不参与查询。没有可用的新标签时，最新版本仍为 `v2.3.0`。

## 测试与预览

运行 `python -m pytest -q tests/test_changelog.py` 验证版本查询、卡片和文字回复。需要预览图片时，先启动[出图服务](../operations/render_server.md)，再运行以下命令。

```bash
python scripts/preview/preview_changelog.py                      # 全部类型
python scripts/preview/preview_changelog.py --only stats         # 只渲染一类
python scripts/preview/preview_changelog.py --only index --page 2
python scripts/preview/preview_changelog.py --only version --version v1.13
python scripts/preview/preview_changelog.py --only search --keyword 雷达
```

输出在 `output/`，文件名 `cl-<类型>.png`（多页时带 `-01`、`-02` 后缀），
每行会打印字节数与标题，方便确认渲染成功。类型取值为
`latest` / `index` / `stats` / `help` / `search` / `version`。
