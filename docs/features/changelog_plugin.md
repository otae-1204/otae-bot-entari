# 更新日志插件（plugins/changelog）

本插件提供面向 Bot 用户的“我们这个 Bot 都更新了什么”查询界面：`/更新日志` 输出图片卡片，
渲染失败时自动降级为分块纯文本。

## 命令

| 输入 | 行为 |
| --- | --- |
| `/更新日志` | 最新一个版本的详情卡 |
| `/更新日志 列表 [页码]` | 全部版本目录，每页 12 个 |
| `/更新日志 <版本号>` | 指定版本详情，支持前缀（`v1.14`、`1.14`） |
| `/更新日志 <序号>` | 按目录序号取版本，`1` 即最新 |
| `/更新日志 <关键词>` | 在版本号、日期、标题、概括、标签与每条更新正文里检索 |
| `/更新日志 统计` | 版本数、更新条数、覆盖提交数与按类型的条数分布 |
| `/更新日志 帮助` | 命令说明卡 |

别名：`/更新`、`/changelog`、`/版本`。`/更新日志` 作为命令头要求词边界，
所以 `/更新群信息`、`/更新服务器昵称` 仍由各自插件处理，不会被拦截。

## 版本号来源

版本号按提交时间窗口由人工划定在 `plugins/changelog/changelog.json` 中（自 `v1.0.0` 2026-06-17 迁移到 Entari 起持续递增；生产发布自 v2 起同步在合并提交上打轻量标签 `vX.Y.Z`）。
同一天可以拆成两个版本（如 v1.14.0 与 v1.15.0 都在 2026-09-16），窗口首尾相接、不重叠即可。

版本号 `vX.Y.0` 中，`X` 表示“阶段”而非语义化大版本；`Y` 按时间递增。
划分原则是让每个版本对应一件用户能感知到的事（一个插件上线、一次卡片改版、
一批修复），而不是按提交数或等长时间切分。

> `scripts/ops/_regroup_changelog.py` 里的 `VERSIONS` 表是最初一次性重组的产物
> （把按日期聚合的 schema 1 数据改成按版本聚合的 schema 2）。**不要再次运行该脚本**：
> 它只接受 schema 1，对现在的数据会直接拒绝执行，因为重新运行会按版本窗口重新
> 贴标签、把每条更新的 `date` 改成窗口结束日。新增版本请直接修改 JSON。

## 新增一次更新

日常维护只需**修改 `plugins/changelog/changelog.json`，并使 `--check` 通过。**

### 1. 检查哪些提交尚未被覆盖

```bash
python scripts/generate_changelog.py --check     # 默认动作；不一致时退出码 1
python scripts/generate_changelog.py --report    # 覆盖统计
python scripts/generate_changelog.py --draft     # 打印未覆盖提交的骨架
```

`--check` 失败时会逐条指出问题，例如遗漏了提交：

```text
[FAIL] plugins/changelog/changelog.json 与 git 历史不一致：
  - releases[1]（v1.14.0）的 highlights 必须是非空数组。
  - 有 1 个提交没有被任何版本覆盖：0f9bd8f
```

### 2. 把提交写进某个版本

`--draft` 输出的是**可以直接粘贴的 JSON**，按提交日期分好组：

```json
{
    "kind": "feat",
    "date": "2026-09-16",
    "text": "待补写：说明这次改动对用户意味着什么。",
    "commits": [
        "0f9bd8f"
    ]
}
```

将该结构粘贴至对应版本的 `highlights` 数组中，将 `text` 修改为面向用户的通俗说明，
必要时调整 `kind`。单次改动涉及多个提交时，将其一并归入同一个 `commits` 数组——
**一条 highlight 说明一件事**，而不是一个提交一条。

若这批提交属于尚未创建的新版本，则在 `releases` 数组**最前面**（最新的在最前）
新增一项：

```json
{
    "version": "v1.15.0",
    "date": "2026-09-17",
    "from": "2026-09-17",
    "to": "2026-09-17",
    "title": "一句话版本标题",
    "summary": "一句话概括这个版本做了什么。",
    "tags": ["雷达"],
    "highlights": [ ... ]
}
```

字段约束（`models.py` 与 `--check` 双重把关）：

| 字段 | 约束 |
| --- | --- |
| `version` | 唯一，不能重复 |
| `from` / `to` | 提交日期必须落在这个闭区间内；`from > to` 报错 |
| 相邻版本窗口 | 不能重叠 |
| `releases` 顺序 | 必须按时间倒序（最新在前） |
| `kind` | 只能是 `feat`/`fix`/`perf`/`refactor`/`docs`/`chore`/`style`/`test` |
| `text` | 非空 |
| `commits` | 非空；每个短哈希必须真实存在、**全局恰好出现一次** |
| `date`（highlight） | 必须等于所包含提交的提交日期 |

`date` 与窗口不一致是最常见的报错，报错信息会同时给出两个值：

```text
  - releases[1]（v1.15.0）highlights[1] 的提交 0f9bd8f 提交日期是 2026-09-16，却标注为 2026-09-17。
```

根据报错将 `date` 修改为提交日期（或将窗口放宽）即可。

### 3. 运行三层校验

```bash
python scripts/generate_changelog.py --check        # 数据与 git 对齐
python -m unittest tests.test_changelog            # 数据 / 文本 / 卡片
```

### 4. 目检卡片（可选）

修改文案后若需查看卡片效果，可运行预览脚本——它使用**线上同一条渲染路径**，
但不发送消息、不连接网络：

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

### 关于 `head` 与 `generated_from`

`changelog.json` 顶层的 `head` 记录生成时的仓库 HEAD，`generated_from` 记录
首次生成时的统计。**两者都不参与 `--check` 校验**，只是供人工查阅的快照，
所以提交新版本后它们未更新属于正常现象，不影响数据正确性。
真正决定“是否遗漏提交”的只有 `releases` 里的 `commits`。

## 数据链路

```text
git log ──► scripts/generate_changelog.py ──► plugins/changelog/changelog.json
                     (校验)                            (只读数据)
                                                          │
                              ┌───────────────────────────┼───────────────────────────┐
                        models.py                   formatters.py              presentation.py
                    (dataclass + 校验)              (纯文本降级)                (Afterglow 面板节点)  
                                                                                      │
                                                                              rendering.py           
                                                                          (help 同款外框，render-server → PNG)
                                                                                      │
                                                                                 handlers.py
```

- `scripts/generate_changelog.py --check` 负责校验数据一致性：确认 `changelog.json` 里
  每个**非 merge 提交恰好出现一次**——不重不漏，也不含未知提交。
  `tests/test_changelog.py` 会调用该校验，因此数据一旦与 git 历史不一致，测试即失败。
- `plugins/changelog/changelog.json`（schema 2）是唯一数据源，**只读**，
  插件运行时不访问 git、不发送网络请求。
- `formatters.py` 输出纯文本，`presentation.py` 输出卡片视图，两者共享同一份数据，
  所以“图上的内容”和“降级文本的内容”始终一致。

## 分层职责

| 文件 | 职责 |
| --- | --- |
| `models.py` | 只读数据模型与校验（`Changelog` / `Release` / `Highlight`） |
| `formatters.py` | 纯文本渲染，图片投递失败时的降级内容 |
| `presentation.py` | 卡片面板的 Afterglow 节点（`ChangelogPage` / `ChangelogReply`） |
| `rendering.py` | help 同款外框、随机插画，经 Afterglow render-server 出 PNG（`art_card`） |
| `handlers.py` | 命令入口：解析参数、取数据、出图、降级 |

`handlers.py` 不在 import 阶段读取 `.env`、不发送网络请求、不注册定时任务，
这样 `tests/test_architecture.py` 能在没有 `.env` 的临时沙箱里导入它。

## 投递约定

`_reply` 先将**所有**页面渲染完成，再开始发送第一张图：宁可整体失败降级为文本，
也不让用户收到半套卡片。降级只发生在真正的异常上，`asyncio.CancelledError` 直接重新抛出，
不拦截取消信号。

## 卡片风格

卡片与 help 共用同一套外框：蓝色横幅、插画虚化底、磨砂面板、右侧插画立牌，横幅右侧的白色胶囊留空。
外框、主题、图库与选图规则直接调用 `otae_bot/infrastructure/rendering/art_frame.py`，与 help 共用一份（见 `docs/development/help_cards.md`“同模板的其他卡片”），`presentation.py` 只编写面板内容。
主色、页宽（1325 px）、立牌宽度、字体与模糊半径都从 `art_frame.HelpTheme` 读取，
help 修改配色时更新日志同步变更；只有最小卡片高度单独定为 460 px，内容较短的页面不会留出大面积空白。
按 1x 渲染，与 help 一致。

插画和 help 一样从 `art_frame.shared_gallery()`（即 `assets/image/help/art/gallery.json`）**每次随机选取**。立牌能露出
多少主体取决于卡片高度，而高度要渲染完成才知道，所以 `art_card.render_card`（更新日志的 `rendering.render_page` 直接调用它）先随机选取一张出图，
测出高度后，若这张在立牌里露出的比例低于 `art_frame.WINDOW_VISIBILITY_FLOOR`，就从合适的
插画中重新选取一张再出一次；测得的高度按页面内容记录在内存中，同一张卡片下次直接按该高度选图，不再重复渲染。

字体由 render-server 常驻加载（HarmonyOS Sans SC），插画以仓库内路径交给 render-server 从其 `localRoot` 读取，
渲染全程零联网（render-server 的 `allowHosts` 为空，见 `docs/operations/render_server.md`）。

版本页按类型分组、连续编号，更新达到 3 条时分两栏排；目录与检索都是两栏，每行带版本号、日期、
标签、标题、两行摘要与各类型条数；统计页左边是各版本更新条数柱状图（最多的一版标深色），
右边是按类型合计。多日版本的文本降级会在每条更新后注明日期。
`generated_from.commit_count` 应等于数据里实际收录的提交数（记账提交不计入），
“更新统计”卡片显示的就是这个数。

## 维护方式

新增一次更新后：

1. 运行 `python scripts/generate_changelog.py --check`，检查哪个提交尚未被覆盖。
2. 按需要将该提交归入已有版本窗口，或在 `changelog.json` 里新增一个版本。
3. 运行 `python -m unittest tests.test_changelog` 确认数据、文本、卡片三层校验均通过。
