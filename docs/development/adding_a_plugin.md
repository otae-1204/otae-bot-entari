# 新增插件

本文以假想的天气插件 `plugins/weather/` 为例说明插件写法。底层规则见 [架构规范](architecture_conventions.md) §6、§7；实现可参照现有插件（`status`、`usage_stats`、`McWikiQuery`、`mcsm`、`tibo_radar`）。

## 目录

```text
plugins/weather/
  __init__.py     只有一行 import，不写其他内容
  handlers.py     指令入口，负责解析参数、调用 service 与回复，保持精简
  service.py      业务逻辑，不 import Entari、不接触消息元素，可单独测试
  config.py       Settings 子类与读取函数
  store.py        data/weather/ 下的读写封装
  draw.py         出图逻辑，返回 PNG 字节
```

插件目录名 `weather` 就是插件的键（群功能开关、指令统计与 `/功能` 参数均按目录名索引），确定后不要改名。插件不声明 metadata；`otae_bot/plugin_registry.py` 按目录自动发现，凡包含 `__init__.py` 的子目录即加载。

`__init__.py` 按 `tests/test_architecture.py` 要求，只能包含文档字符串与 `from .handlers import *`：

```python
"""Entari plugin entrypoint; command registration lives in handlers."""

from .handlers import *  # noqa: F401,F403
```

## 配置

在 `config.py` 中定义配置类与读取函数：

```python
from otae_bot.config.model import Settings, field
from otae_bot.config.settings import plugin_settings


class WeatherSettings(Settings):
    """天气查询（/天气）"""

    api_key: str = field(default="", description="天气接口 API Key（密钥）")
    push_minutes: int = field(default=60, description="订阅推送间隔分钟数")


def weather_settings() -> WeatherSettings:
    return plugin_settings("weather", WeatherSettings)
```

随后在 `entari.example.yml` 的 `plugins:` 下按目录名补充配置段，每项写明默认值和注释，密钥使用 `${{ env.名字 :- }}` 引用：

```yaml
  # 天气查询（/天气）
  plugins.weather:
    api_key: "${{ env.WEATHER_API_KEY :- }}"   # 天气接口 API Key（密钥）
    push_minutes: 60   # 订阅推送间隔分钟数
```

再在 `.env.example` 中添加 `WEATHER_API_KEY=`。核对这两处配置的测试位于 `tests/test_config.py::ExampleFileTests`，其中 `test_every_setting_is_documented_with_its_default` 要求每个字段均出现在 `entari.example.yml` 且取值等于默认值（新模型需加入该类 `models()` 的插件表），`test_every_referenced_secret_is_in_env_example` 要求引用的每个密钥均登记在 `.env.example` 中。

插件在缺少配置时仍须正常加载，模块在 `import` 阶段不因缺少密钥失败，被调用时向用户回复“未配置”。

## 指令

在 `handlers.py` 中注册指令：

```python
from __future__ import annotations

import asyncio

from arclet.alconna import Alconna, Args
from arclet.entari import MessageChain, Session, command
from arclet.entari.command import Match
from arclet.letoderea import ExitState
from loguru import logger

from otae_bot.messaging import media

from .config import weather_settings
from .draw import draw_weather
from .service import query_weather

weather_cmd = Alconna(["天气", "weather"], Args["city;?", str])


@command.on(weather_cmd)
async def handle_weather(session: Session, city: Match[str]) -> None:
    name = city.result.strip() if city.available else ""
    if not name:
        await session.send("用法：/天气 <城市>")
        return
    if not weather_settings().api_key:
        await session.send("天气查询未配置。")
        return
    report = await query_weather(name)
    try:
        await session.send(MessageChain([media.png(await draw_weather(report))]))
        return
    except (ExitState, asyncio.CancelledError):
        raise
    except Exception as error:  # noqa: BLE001 - 出图失败时回退为文本回复
        logger.warning("[weather] card fell back to text: {}", type(error).__name__)
    await session.send(report.text)
```

- 指令回复一律调用 `session.send`。群功能开关和指令统计由应用启动时安装的全局钩子自动处理，插件无需判断“本群是否开启”。
- 异常处理在 `except Exception` 之前需要先有 `except ExitState: raise`（`asyncio.CancelledError` 同理），否则 `finish()` 信号会被误拦截。
- 多段自由文本参数使用 `Args["rest;?", MultiVar(AnyString)]` 配合 `otae_bot.messaging.inbound.get_rest(rest)` 提取（参见 `usage_stats`）。

## 出网、图片与数据

- 外部网络请求统一调用共享客户端 `otae_bot.infrastructure.http.client.fetch_json(url, *, namespace=..., params=...)` 与 `fetch_bytes`，不自建 `httpx` 客户端。
- 图片只从字节构造，调用 `media.png(data)`、`media.image(data)` 或 `media.file(data, name)`，静态资源调用 `media.image_file(path)`。媒体的上传或内联由 `otae_bot/pipeline/outbound_media.py` 处理，插件不写临时文件、不调用 `upload.create`（守卫 R9）。
- Pillow 出图提交至共享线程池 `await run_image_render(renderer, *args)`（`otae_bot.infrastructure.rendering.executor`）；HTML 卡片使用共享浏览器（`otae_bot.infrastructure.rendering`）。
- 运行时数据存放在 `data/weather/`，通过 `otae_bot.infrastructure.storage` 读写，例如 `JsonStore("data/weather/subscriptions.json")`（参见 `plugins/mcsm/store.py`）。插件不向源码目录写入运行数据。
- 各类 ID 一律按不透明字符串处理，不调用 `int()`；识别群组读取 `guild`，指定发送目标读取 `channel`。

## 主动推送

定时任务使用 `otae_bot.scheduling.jobs.timer` 调度，主动消息经 `otae_bot.delivery.deliver` 发送，插件不自行选择账号：

```python
from otae_bot.delivery import Target, deliver
from otae_bot.scheduling.jobs import timer


async def _push() -> None:
    for group_id, text in await due_reports():
        result = await deliver(Target.group(group_id), text)
        if not result.sent:
            logger.info("[weather] push to {} not sent: {}", group_id, result.status)


timer.add_job(_push, "interval", minutes=weather_settings().push_minutes,
              id="weather_push", replace_existing=True, max_instances=1)
```

函数签名为 `async def deliver(target: Target, message, *, account: Account | None = None, plugin: str | None = None) -> DeliveryResult`。该函数不直接抛出发送异常，`status` 取值为 `SENT`、`SUPPRESSED`（目标群已关闭该插件）、`NO_ACCOUNT` 或 `FAILED`；需要转为异常时调用 `result.raise_for_failure()`。向私聊发送时使用 `Target.private(user_id)`。

## 需要同步登记的位置

| 位置 | 登记内容 |
|---|---|
| `otae_bot/groups/features.py` 的 `PLUGIN_NAMES` | 新增 `"weather": ("天气", "weather")`，其中首项是 `/功能 列表` 展示的中文名，其余是 `/功能 开启/关闭` 可用的别名 |
| `entari.example.yml`、`.env.example` | 见上文“配置”一节 |
| `tests/test_config.py` 的 `ExampleFileTests.models()` | 插件含 `Settings` 子类时加入该列表 |
| `scripts/help_pages.json`、`plugins/help_plugin/handlers.py` 的 `TOPIC_MAP` | 需要 `/help weather` 帮助图片时补充页面配置和主题映射并重新出图，见 [帮助卡片](help_cards.md) |
| `plugins/changelog/changelog.json` | 合并前收录本次提交（运行 `python scripts/generate_changelog.py --check` 核对） |

`otae_bot/plugin_registry.py` 无需修改。

## 测试

新增测试使用 `tests/support/dispatch.py` 走真实事件路径，不使用 `SimpleNamespace` 冒充事件或会话（见架构规范 §9.1）。`service.py` 不依赖 Entari，可直接编写单元测试。具体写法见 [测试](testing.md)，样例见 `tests/test_forkout.py`。

凡改动涉及消息收发路径的，还须按 [实测](../operations/live_testing.md) 在测试群内实测。
