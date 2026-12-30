# CLAUDE.md

本项目是基于 Entari 与 Satori 的 QQ 机器人，`otae_bot/` 存放应用骨架与共享代码，`plugins/` 下包含 19 个功能插件。外部经原生 Satori（`entari.yml` 的 `basic.network`）或进程内的边界适配器（`plugins.server`，支持连接 LLBot 的 OneBot 11 WebSocket 与 QQ 开放平台的官方机器人 WebSocket）接入。完整约定见 `docs/development/architecture_conventions.md`，文档索引见 `docs/index.md`。

## 不可违反的规则

- 系统内部统一使用 Satori 的事件、消息元素与接口。
- 平台协议只能出现在 `otae_bot/boundary/`（包括 OneBot 动作名、`internal/` 调用、平台 HTTP 地址与令牌）。
- 业务与核心代码只使用 Entari 与 Letoderea 的公开接口，不执行 monkeypatch。唯一例外文件是 `otae_bot/pipeline/framework_hooks.py`（Letoderea 全局传播器），其他模块只能经它间接使用。
- 各类 ID 均视为不透明字符串，不调用 `int()`，不从中解析含义，且不混用 `guild` 与 `channel`。
- 代码不按平台名或适配器名编写分支，应查询 `features` 或直接尝试并在失败时降级。
- 定时任务与后台任务的主动消息一律走 `otae_bot.delivery.deliver`；指令内回复使用会话对象。
- 图片等媒体只用字节构造（`otae_bot.messaging.media.png(...)` 等）或公网 URL；上传与内联由 `otae_bot/pipeline/outbound_media.py` 统一处理，插件不写临时文件、不发本地路径、不自行调用 `upload.create`（守卫 R9）。
- 异常处理在 `except Exception` 之前必须先有 `except ExitState: raise`（`asyncio.CancelledError` 同理）。
- 插件目录名就是持久化数据键（用于群功能开关、指令统计与 `/功能` 参数），不得重命名已有插件目录。
- 插件直接使用 Entari 原生写法（`command.on`、`listen`、`Session`）；已删除的 NoneBot 风格兼容层 `otae_bot/compat` 不得重建（守卫 C1）。

## 分层（依赖只能向下）

| 层 | 目录 | 不可以依赖 |
|---|---|---|
| 插件 | `plugins/<名字>/` | 其他插件、`otae_bot.boundary`、平台协议 |
| 核心 | `otae_bot/{groups,hypergryph,command_usage,delivery,pipeline,accounts,identity,messaging,scheduling}` | `plugins`、`boundary` |
| 基础设施 | `otae_bot/{infrastructure,config}` | Entari（`config` 例外，只可用 `arclet.entari.config`）、satori、`plugins`、其他 `otae_bot` 包 |
| 边界 | `otae_bot/boundary/` | `plugins`、核心包 |

`otae_bot/application.py` 负责装配，是唯一可以 `import` `otae_bot.boundary` 的非边界模块。

## 测试与守卫

- 运行全量测试使用 `.venv/bin/python -m pytest -q -p no:cacheprovider -n auto`（并行约 40 秒；不加 `-n` 串行约 4 分钟）。
- 检查守卫使用 `.venv/bin/python -m tests.support.boundary_guard --report` 查看清单，使用 `--write` 重写基线 `tests/fixtures/boundary_guard_baseline.json`。基线只许缩小，不能靠 `--write` 放行新违规。规则 R1–R7 约束协议边界，R8 禁止在 `otae_bot/config/` 之外直接读取环境变量，R9 禁止媒体带本地路径与管线外直接上传，L1–L4 约束分层，C1 禁止 `import` 已删除的兼容层 `otae_bot.compat`，A1 禁止在 `async def` 里直接执行同步文件、SQLite、子进程 I/O 或调用未 `await` 的 `store` 方法（改用 `await asyncio.to_thread(...)`）。
- 已知失败与不稳定用例的唯一清单位于 `docs/development/testing.md`。出现失败时应单独重跑确认，并在提交说明里写明。
- 执行启动冒烟验证时，先运行 `cp entari.example.yml entari.yml` 并把 `basic.network` 唯一连接项的端口改为 `1`，随后运行 `timeout -s INT 25 .venv/bin/python bot.py`。程序应加载 19 个插件，除连接失败外无 `ERROR` 或 `Traceback`；验证完毕后删除 `entari.yml`（该文件不纳入 Git）。

## 配置

- `entari.yml`（不纳入 Git，模板为 `entari.example.yml`）存放全部设置；`.env` 只放密钥，经 `"${{ env.名字 :- }}"` 引用。旧部署使用 `scripts/convert_config.py` 转换，见 `docs/operations/configuration.md`。
- 插件设置为 `otae_bot.config.model.Settings` 子类，通过 `plugin_settings("<目录名>", 模型)` 读取；核心设置位于 `otae:` 段（`core_settings()`）。测试中使用 `settings.override({...})`，不要修改 `os.environ`。
- `otae_bot/config/` 之外不直接读取环境变量（守卫 R8）；新增配置项须写入 `entari.example.yml`（由测试核对）。

## 中文文档与界面文案

完整细则、调研依据与正反示例见 `docs/development/ux_writing.md`。技术文档、议题、问卷以及卡片与用户回复遵守以下约定（日志、内部调试命令如 `/ef dev`、管理员诊断输出、转载资料与上游原始报文不受此限）。

- 文档、议题与文案使用正式书面语，优先选用书面双音节词，句中写明动作主语，消除口语腔与拟人语气，不使用标签式拼贴句、口号式短句和套话；修订既有文档时不添写原文以外的信息，不擅自加重语气，完整保留不确定性与限制条件表述。
- 标点遵循 GB/T 15834-2011。横排中文使用全角标点及双引号 `“ ”`、单引号 `‘ ’`（不使用直角引号 `「 」`；存量代码与 `scripts/help_pages.json` 中的约 610 处 `「 」` 随对应代码或帮助页修改逐步替换），限制冒号管辖范围且不在同一句内套用冒号；中文与半角英文、数字间加半角空格（`%`、`°` 紧贴数字），标题、标签与短项末尾不加句号，专有名词保持官方大小写。
- 议题客观陈述现象与验收条件，指代上下文须写明议题编号、提交哈希或文档章节，不按发言时间模糊指代；问卷题干保持中立、无诱导、一题一事且选项对称互斥。
- 卡片信息靠分组、层级和位置表达，只放数据本身以及必要的标签、单位、时间与来源，不加概括性副标题或“本卡展示……”等说明词，上下文已明确的冗余计数不重复印；界面状态与标签统一采用游戏或平台领域原词（如 `Lv Ⅷ`、`Paper`、`Java 版`），不暴露内部 ID、枚举名或开发者自造词。
- 界面严格区分缺值、零值与空态。无业务意义的零值直接隐藏，缺值留空或显示 `--` 且禁止附带默认值推断（如 `--` 配“已回满”），空态交代事实并给出下一步可执行指令。
- 用户回复统一称呼“你”（不用“您”）；缺少参数时直接给出 `用法：/<指令> <必填参数> [可选参数]` 或范围（2026 年 10 月改写遗留的 `格式：` 等存量代码随对应插件修改逐步统一为 `用法：`），不用“格式错误”“参数错误”等指责口吻；报错写明原因与处理方法，原始异常只进日志不发给用户；克制使用感叹号。

## 提交与分支

- `main` 必须始终保持可部署。架构改动在独立分支上进行；未经仓库所有者确认，不推送、不合并到 `main`。
- 一个提交只做一件事；移动文件与修改逻辑分开提交，移动提交不夹带行为变化。
- 提交说明使用中文，格式为 `类型(范围): 摘要`，正文写明改了什么、为什么改以及如何验证（通过数、仍失败的已知用例）；未经实测的写明“未实测”。
- 提交说明不加 `Co-Authored-By` 或任何 AI、工具署名。
- 临时分支与 `git worktree` 在合入或废弃后应及时清理，避免在主仓外残留过期工作树与已合入分支。
- 避免将大体积二进制字体、设计源文件（如 `.psd`）或临时构建产物直接纳入 Git 历史。
- `plugins/changelog/changelog.json` 仅保留历史记录，禁止新增条目或修改文件内容。面向用户的更新说明只写在正式发布的 Git 附注标签中。经仓库所有者确认发布后，才可创建标签（`git tag -a vX.Y.Z`），核对后推送该标签。不维护 GitHub Releases，不为零碎补丁打标签。

## 实测与线上安全

- 改动收发消息路径必须实测，只使用测试账号、只在指定测试群内进行，并开启双向白名单限制（只接收测试群消息、只向测试群发送，做法见 `docs/operations/live_testing.md`）。
- 线上环境默认只读，除非收到明确要求才执行变更，且须逐步确认、不批量执行。
- 生产环境通过 Git 同步代码。先按[发布步骤](docs/operations/deploy.md)将正式版本合入并推送至 `origin/main`，再推送附注标签。确认生产目录无本地改动后，运行 `git pull --ff-only --tags origin main`，核对标签和当前提交后重启机器人。避免长期绕过上游打包覆盖或在线上保留未提交补丁。
- 开发与排查过程不复制凭据存储到开发机或其他位置；需要了解存储结构时只远程查询记录条数和键名形状。
