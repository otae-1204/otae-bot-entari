# Tibo 雷达（plugins/tibo_radar）

本插件采集 `codexradar.com`、`codex-reset.com` 以及自建 X RSSHub 兜底源的公开数据，跟踪 Codex 额度重置事件和 Tibo 在 X 上的重置相关动态，使用仓库统一的 Afterglow 出图服务渲染查询卡片与群推送告警，并在出图服务不可用时自动降级为纯文本。

## 指令

根指令为 `/tibo`，别名为 `/雷达`。查询类指令在本地缓存为空或超过刷新周期时自动拉取一次。

| 指令 | 说明 | 场景 / 权限 |
|---|---|---|
| `/tibo`（`总览` `概览` `overview`） | 综合雷达看板：当前状态、距上次完成重置、近 28 天重置节奏热力图、北京时间高发时段柱图、最新 3 条重置信号与采集源健康 | 群聊、私聊 |
| `/tibo 动态 [直接\|全部] [数量]`（`最新` `feed`） | 查看 Tibo 动态，默认仅看重置相关（5 条），支持筛选 `直接` 或 `全部`，范围 1–20，每页 5 条 | 群聊、私聊 |
| `/tibo 状态`（`reset` `重置`） | 当前重置预告、预计窗口与最近完成重置对比 | 群聊、私聊 |
| `/tibo 最近`（`last`） | 最近一次已完成重置（区分官方确认与实测已重置） | 群聊、私聊 |
| `/tibo 历史 [数量]`（`history`） | 重置事件时间线，默认 6 条，范围 1–20，每页 6 条 | 群聊、私聊 |
| `/tibo 刷新`（`refresh`） | 强制向所有已启用数据源拉取最新数据（受冷却保护） | 群聊、私聊 |
| `/tibo 订阅 [全部\|直接]`（`subscribe` `sub`） | 开启本群重置推送（仅推送重置相关内容，默认灵敏度为 `全部`，含疑似/间接信号） | 仅群聊；群主、管理员或 SUPERUSER |
| `/tibo 灵敏度 <全部\|直接>`（`订阅 灵敏度`） | 按群切换推送灵敏度：`全部`（含疑似/间接）或 `直接`（仅直接信号与明确重置事件） | 仅群聊；群主、管理员或 SUPERUSER |
| `/tibo 取消订阅`（`unsubscribe` `unsub` `退订`） | 关闭本群重置推送 | 仅群聊；群主、管理员或 SUPERUSER |
| `/tibo 订阅状态`（`订阅 状态` `substatus`） | 查询本群开关、灵敏度档位、最新推送时间、投递方式与失败退避状态 | 仅群聊 |
| `/tibo 帮助`（`help` `?`） | 纯文本使用说明 | 群聊、私聊 |
| 引用卡片回复 `/link` | 提取该卡片对应的 X 原帖链接（卡片不再直接附带长链接文本，图角提供提示） | 群聊、私聊 |

## 配置

配置位于 `entari.yml` 的 `plugins: plugins.tibo_radar:` 段（对应 `plugins/tibo_radar/config.py`），全部字段均可留空：

| 键 | 默认 | 说明 |
|---|---|---|
| `refresh_minutes` | 10 | 采集周期分钟数（2–1440） |
| `timeout_seconds` | 15 | 单次请求超时秒数（3–60） |
| `codexradar_enabled` | true | 是否采集 `codexradar.com` |
| `rss_fallback_enabled` | true | 是否启用自建 X RSSHub 兜底源 |
| `rss_fallback_url` | `https://rss.starfreedomx.top/twitter/user/thsottiaux` | 自建 X 推文 RSS/Atom/JSON Feed 兜底地址 |
| `rss_fallback_only_when_stale` | false | `false` 每轮并行补齐；`true` 仅在主源异常或滞后时拉取 |
| `manual_refresh_cooldown_seconds` | 60 | 手动 `/tibo 刷新` 冷却秒数（10–3600） |
| `subscription_batch` | 20 | 群订阅每次最多推送条数（1–100） |
| `subscription_max_pages` | 1 | 群订阅每次最多推送页数（1–10） |
| `codexradar_url` | `https://codexradar.com/` | codexradar 页面地址 |
| `feed_url` | `https://codex-reset.com/api/feed?locale=zh` | 动态 feed 接口 |
| `timeline_url` | `https://codex-reset.com/api/timeline?locale=zh` | 重置时间线接口 |
| `llm_api_key` | 留空 | 可选 OpenAI 兼容 LLM 密钥（经 `.env` 的 `TIBO_LLM_API_KEY` 注入；留空关闭） |
| `llm_base_url` | `https://api.deepseek.com` | 可选 LLM 接口基址 |
| `llm_model` | `deepseek-v4-flash` | 可选 LLM 模型名 |
| `llm_timeout_seconds` | 20 | 单次 LLM 调用超时秒数（5–60） |
| `llm_max_per_refresh` | 6 | 每轮采集最多补全的新帖条数（1–30） |

## 数据与推送

- `data/tibo_radar/tibo_radar.db`（SQLite）保存动态、重置事件、来源健康、元信息、群订阅游标与事件状态标记。
- 配置 `llm_api_key` 后，采集入库阶段会对缺少译文或解读的新帖（含自建 X 兜底源）调用一次 LLM 补齐中文翻译、语境解读与语义级重置判定，并落库去重避免重复调用；未配置或调用失败时自动降级为规则判定。
- 三源合并优先级：`codexradar`（中文译文与模型解读） > `codex-reset`（中文摘要与时间线） > `x-rss`（自建 RSSHub 兜底原帖）。
- 群订阅**仅推送与重置相关的内容**，自动过滤日常无关帖；同一推文同时关联新帖与重置事件时合并为一条告警卡，并在事件状态升级（如预告窗口变为实测/确认完成）时再次推送。
- 卡片使用 Afterglow 渲染服务生成（`plugins/tibo_radar/rendering.py`），渲染服务不可用或发送失败时自动降级为纯文本。本地预览可执行 `.venv/bin/python scripts/preview/preview_tibo_radar.py --live`。
