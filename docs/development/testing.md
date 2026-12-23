# 测试

测试编写规则见 [架构规范](architecture_conventions.md) §9。本文是测试命令、辅助工具和已知失败用例的唯一清单。

## 运行

```bash
.venv/bin/python -m pytest -q -p no:cacheprovider -n auto              # 全量，并行，约 40 秒
.venv/bin/python -m pytest -q -p no:cacheprovider                      # 全量，串行，约 4 分钟
.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_forkout.py  # 单个文件
.venv/bin/python -m pytest -q -p no:cacheprovider "tests/test_endfield_daily.py::DailyAccountViewTests"  # 单个类或用例
```

`-n` 参数来自 `pytest-xdist`（`requirements-dev.txt`）。串行耗时大半花在约 20 个真实事件测试上，每个测试都会在独立子进程里完整启动一次应用（约 7 秒，其中多数是 Entari 按源码重新编译插件模块），并行执行后各子进程无需相互等待。

开发人员在每次提交前须运行全量测试，并在提交说明中写明通过数和仍失败的已知用例。

## 真实事件测试（`tests/support/dispatch.py`）

`run_scenarios(body)` 在临时目录里启动一个子进程，调用 `create_app()` 装配全部插件（含群开关和指令统计），并用真实 Satori 事件驱动；测试环境只伪造协议的 HTTP 调用（`Protocol.call_api`），并记录 bot 发出的内容。场景脚本必须以打印 `ALL-OK` 结束。脚本内可直接使用的对象与函数包括 `app`、`plugin(name)`、`make_account(...)`、`default_account`、`await say(content, user=..., group=..., private=..., account=...)`（返回本次发出的 Satori XML 列表）、`account.protocol.calls` / `account.protocol.answers[action]` 与 `run(coro)`。

以下示例摘自 `tests/test_forkout.py`：

```python
from tests.support.dispatch import run_scenarios

SCENARIOS = r'''
account = default_account
account.protocol.answers['guild.member.get'] = lambda params: {
    'user': {'id': params['user_id'], 'name': 'QQ名' + params['user_id']}, 'nick': '群名片' + params['user_id'],
}

async def main():
    assert await say('/forkrank') == ['本群暂无被叉记录。']
    from otae_bot.groups.features import feature_store, group_scope
    feature_store.set_enabled(group_scope(account, '100'), 'forkout', False)
    assert await say('/forkrank') == []          # 群功能关闭后不响应
    print('ALL-OK')

run(main())
'''


class ForkoutDispatchTests(unittest.TestCase):
    def test_commands_through_the_real_event_path(self):
        result = run_scenarios(SCENARIOS)
        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-6000:])
        self.assertIn("ALL-OK", result.stdout)
```

新编写的测试不要使用 `SimpleNamespace` 冒充事件和会话。

## 配置

测试中临时修改配置应调用 `settings.override({...})`（字典结构同 `entari.yml`，分为 `basic` / `otae` / `plugins`），不要修改 `os.environ`：

```python
from otae_bot.config import settings

with settings.override({"plugins": {"plugins.bilibilibot": {"lottery_filter_uids": "*"}}}):
    ...
with settings.override({"otae": {"browser": {"concurrency": "3"}}}):
    ...
```

需要走真实配置加载流程（读取 `entari.yml` 和 `.env`）时，调用 `tests/support/config.py` 的 `loaded_config_file(yml, env)`。

## 守卫

```bash
.venv/bin/python -m tests.support.boundary_guard --report   # 按规则列出现有违规及行号
.venv/bin/python -m tests.support.boundary_guard --write    # 按当前代码重写基线
```

`tests/test_boundary_guard.py` 会对比 `tests/fixtures/boundary_guard_baseline.json`，出现新增违规即失败，已修复的条目必须从基线删除。基线只许缩小，不能用 `--write` 放行新违规。扫描范围覆盖 `otae_bot/` 和 `plugins/`。

| 规则 | 名称 | 检查内容 |
|---|---|---|
| R1 | onebot-action | OneBot 动作名（`send_group_forward_msg`、`get_msg`、`onebot11/…` 等） |
| R2 | internal-call | `internal` / `request_internal` 调用，`internal/` 路径字符串 |
| R3 | onebot-http | OneBot HTTP 地址、令牌及旧 OneBot 模块 |
| R4 | framework-private | Entari / Letoderea 的下划线模块和名字、`global_propagators`、`_scope` / `_origin` 等私有属性 |
| R5 | numeric-id | 对 user/group/guild/channel/self id 做 `int()` |
| R6 | platform-name | 按 `platform` / `adapter` 字符串比较分支 |
| R7 | event-class-name | 用 `type(x).__name__` 等类名字符串判断事件 |
| R8 | direct-env-read | `otae_bot/config/` 之外的 `os.getenv` / `os.environ` |
| R9 | local-media-path | 媒体元素带本地路径；管线和边界之外调用 `upload.create` |
| L1 | plugin-cross-import | 插件 import 其他插件 |
| L2 | boundary-import | 边界和 `application.py` 之外 import `otae_bot.boundary`、`satori.adapters`、`entari_plugin_server` |
| L3 | infrastructure-upward-import | `infrastructure` / `config` import Entari、satori、`plugins` 或其他 `otae_bot` 包（`config` 可用 `arclet.entari.config`） |
| L4 | core-imports-plugins | `otae_bot` import `plugins` |
| C1 | compat-import | import 已删除的 `otae_bot.compat` |
| A1 | sync-io-in-async | `async def` 里直接调用的同步 I/O，包括 `open()`、`read_text` / `read_bytes` / `write_text` / `write_bytes`、`json.dump` / `json.load`、`tempfile`、`shutil` 复制移动删除、`os.replace` / `os.remove`、`time.sleep`、`subprocess.run` 等、`sqlite3.connect`，以及没有 `await` 的 store 方法调用（接收者名为 `store`、以 `_store` 或 `Store` 结尾） |

R1–R7 不适用于 `otae_bot/boundary/`；R9 不适用于 `otae_bot/pipeline/` 和 `otae_bot/boundary/`。A1 不检查嵌套的同步函数和 lambda，也不检查传给 `asyncio.to_thread`、`run_image_render`、`run_in_executor` 执行的那个可调用对象（其余参数仍在事件循环上求值，照常检查）。

A1 基线里保留的条目均为确认无需移入线程的操作，原因如下（新增同类调用仍会失败，需要先确认线程安全与 I/O 行为再决定是否放入线程）：

| 位置 | 原因 |
|---|---|
| `plugins/mcsm/handlers.py` 的 `_store` 查询（`get_instance`、`has_panel`、`is_admin`、`*_pending_key` 等） | 只读写内存字典，字典只在事件循环上修改且没有锁，不能放入线程；写盘的变更方法已是协程 |
| `plugins/endfield` 的 `archive_store` / `medal_store` / `target.store` 的 `load_*_view` | JsonStore 内存视图，不读写磁盘 |
| `plugins/hyw/handlers.py` 的 `history_store` | 纯内存 LRU，没有锁 |
| `plugins/forkout/handlers.py` 的 `_fork_store.get` / `.items()` | JsonStore 内存读取；写盘已改为 `set_async` |
| `feature_store.is_enabled`（`otae_bot/pipeline/feature_gate.py`、`plugins/group_manager`） | 读取内存缓存，只有进程内第一次调用读取文件 |
| `store.close()`（arknights、tibo_radar、`command_usage/recorder.py`） | 只在 Cleanup / 退出时执行一次 |

## 已知失败与不稳定用例

下表列出全量运行时与具体改动无关的已知失败用例：

| 用例 | 情况 |
|---|---|
| `tests/test_changelog.py::DataIntegrityTests` 的 3 个 | 分支上有未被 `plugins/changelog/changelog.json` 收录的提交时，`test_git_history_is_fully_covered_by_the_data` 与 `test_draft_is_empty_when_nothing_is_uncovered` 会失败，提交日期落在最新版本区间之外时 `test_version_windows_cover_every_commit_date` 也会失败。合并前使用 `python scripts/generate_changelog.py --check` 核对 |

当前没有已知的不稳定用例。

出现失败时应单独重跑确认，并在提交说明里写明失败用例名称以及单独重跑是否通过。不要不作记录而反复重跑直至通过；新发现的不稳定用例应登记到本节。

## 文档链接

`tests/test_docs_links.py` 检查 `README.md`、`CLAUDE.md`、`docs/index.md` 以及 `docs/operations/`、`docs/development/`、`docs/features/` 里的相对链接与反引号包裹的文档路径均指向存在的文件。

## 启动冒烟

```bash
cp entari.example.yml entari.yml
# 把 basic.network 唯一一条的 port 改成 1
timeout -s INT 25 .venv/bin/python bot.py
rm entari.yml
```

启动过程应加载 19 个插件，除连接失败外没有 `ERROR` 或 `Traceback`。`entari.yml` 不纳入 Git，验证结束后删除。

## 实测

改动收发消息路径必须实测，单元测试通过不等于线上链路连通。实测步骤和安全要求见 [实测](../operations/live_testing.md)。
