# HYW 搜索问答

本地命令位于 `plugins/hyw/`。问答、搜索、网页读取和 Markdown 出图由 [Hyw-Frontier](https://github.com/kumoSleeping/Hyw-Frontier) `0a1fede` 完成，本仓库不安装其 Entari 插件包。核心库源码存放在 `vendor/hyw-frontier/`，由 `requirements.txt` 以可编辑方式安装，不需要额外 clone。

2026-10-01 之前的 XML / Playwright 实现已从仓库移除，仍保留在提交 `d80759d` 中；回滚可执行 `git checkout d80759d -- plugins/hyw tests/test_hyw.py tests/test_hyw_evidence.py docs/hyw_plugin.md`。

## 配置

配置项在 `entari.yml` 的 `plugins: plugins.hyw:` 段填写，密钥存放于 `.env` 并通过 `${{ env.X :- }}` 引用，重启机器人后生效。`config_source: llm` 或 `steam` 时，`api_key` / `base_url` / `model` 整组改用 `otae.llm` 或 `plugins.steamInfo` 的 `llm_*`。以下为全部键与默认值：

```yaml
plugins:
  plugins.hyw:
    config_source: hyw
    api_key: "${{ env.HYW_API_KEY :- }}"
    base_url: https://openrouter.ai/api/v1
    model: gemini-3.8-flash
    credentials_file: ""
    vertex_location: global
    vertex_base_url: ""
    proxy: ""
    search_proxy: ""
    render: true
    search_provider: ddgs
    search_mode: turbo
    reader_engine: browser
    max_tool_images: 600
    max_reader_images: 30
    max_concurrent: 2
    timeout: 300
    request_timeout: 90
    reasoning_mode: auto
    max_rounds: 10
    render_timeout: 45
    render_max_images: 16
    render_max_edge: 1024
    home: data/hyw-frontier
    isolate_worker: true
    worker_idle_seconds: 180.0
```

`reasoning_mode: auto` 从 `medium` 开始。有档位映射的模型可根据任务难度调整下一轮的思考强度。对 `deepseek-flash`，HYW 的 `off`、`low`、`medium`、`high` 分别对应 DeepSeek 的关闭思考、`low`、`high`、`max`。指定固定档位会全程使用该档。当 `base_url` 指向 `api.mistral.ai` 且未使用服务账号模式时，插件自动切换为 `mistral` 提供商并按会话启用提示词缓存。

`proxy` 与 `search_proxy` 默认留空，分别继承全局代理（`.env` 的 `HTTP_PROXY` / `HTTPS_PROXY`）与 `proxy` 的结果；填写 `direct` 时表示模型、用户图片或搜索直连，不继承全局代理。

`isolate_worker` 默认为 `true`，插件通过 `plugins/hyw/worker.py` 在独立的可复用子进程中运行 `hyw-frontier` 与 `md2png` 卡片渲染，子进程连续闲置超过 `worker_idle_seconds`（默认 180 秒，设为 `0` 时每次请求后立即退出）自动退出以释放常驻内存；设为 `false` 时回退为主进程内运行。

重试参数由 hyw-frontier 自行从进程环境读取，仍配置于 `.env`：`HYW_RETRY_ATTEMPTS`、`HYW_RETRY_BASE_DELAY`、`HYW_RETRY_MAX_DELAY`、`HYW_RETRY_BUDGET`；`jina` / `parallel` 的 `JINA_API_KEY` / `PARALLEL_API_KEY` 同理。

搜索默认使用 `ddgs`，不需要搜索密钥。`jina` / `parallel` 需要对应的 API Key。网页读取使用 Jina Reader，目标网址会发送至 Jina。

`ddgs` 的每次搜索均在子进程中运行（首次搜索时按需启动，全进程共用最多 3 个，命令行为 `python -c "from multiprocessing.spawn import spawn_main; ..."`）：其底层的 primp 会在并发请求时发生原生崩溃（`Fatal Python error: Aborted`），若在机器人主进程内运行会导致整个进程退出。子进程崩溃仅使当次搜索失败（“DDGS 搜索进程异常退出”），下一次搜索自动切换至新进程；单次搜索超过 20 秒也按超时处理。机器人退出时（Cleanup）会终止这些子进程。

## 使用 Google 服务账号凭据（Vertex AI）

将服务账号 JSON 路径配置到 `plugins.hyw.credentials_file`，或在 `.env` / 环境变量中设置 `GOOGLE_APPLICATION_CREDENTIALS`。凭据文件不要提交至 Git。

服务账号模式下 `base_url` 与 `vertex_base_url` 会被忽略，避免将凭据发送至中转站。端点由 Google 提供商按凭据中的 `project_id` 和 `vertex_location`（默认 `global`）推导。模型名使用 `gemini-3.8-flash` 这种 id，不再将模型名写作 `google/<model>`；提供商字段本身是 `google`。

未配置密钥或凭据文件时插件仍能加载，调用时提示管理员配置。

## 用法

- 发送 `/q 问题` 发起提问，别名为 `/hyw`、`/何意味`。单次最多可附 4 张图，单张原图上限 20 MB，发送前会压缩。
- 引用他人消息再提问时，会附带该条消息的文字、图片、JSON/XML 分享卡片和合并转发。合并转发只读取当前这条，按原顺序展开，不执行小程序、不下载音视频。引用自己的 HYW 回答则继续该对话，会话在内存中保留 1 小时。
- 模型调用遇到 HTTP 408/429/500/502/503/504，或超时、连接中断时，会在本次问答内重试。默认最多 3 次，累计等待不超过 20 秒（`HYW_RETRY_ATTEMPTS`、`HYW_RETRY_BASE_DELAY`、`HYW_RETRY_MAX_DELAY`、`HYW_RETRY_BUDGET`）。确定性的 4xx、DNS 和证书错误不重试。
- `/q 清空` 清除自己在当前会话的续聊和来源记录。
- `/qstop` 取消自己正在进行的问答。
- 回答发出后不再自动附带参考资料。回复一条 HYW 回答再发送 `/link` 或 `/qlink`，才会收到该次的标题和链接。同频道的其他人也可以回复一条公开回答查询来源。

全局同时最多 2 个问答，整轮 300 秒，单次模型请求 90 秒。工具图最多尝试 600 张。卡片由 md2png 绘制；出图失败时回退为纯文本。

## 引用内容来源（合并转发、卡片）

`/q` 不再另行查询引用的消息，仅读取事件携带的内容。经 OneBot 边界（`entari.yml` 的 `plugins.server.adapters`）接入时，边界适配器
（`otae_bot/boundary/onebot11.py`）将引用封装为 `<quote id>`，内部包含 `<author>` 和原消息内容；
被引用的是合并转发时，内容为 `<message id="<resid>" forward="true">`，子元素是各条 `<message>`，
每条以 `<author id name/>` 开头（嵌套转发最多 3 层、总共 200 条）。HYW 按原顺序展开每条的发送者、
文字和图片，嵌套的转发同样展开；展开时仍受深度、2000 条消息、32 000 字节文本和 20 张图片的上限约束。

QQ 卡片是扩展元素 `<onebot:json data>` / `<onebot:xml data>`，LLBot 原生 Satori 下是 `<llonebot:ark data>`，
三者均支持读取；消息中不含这些元素时不作处理。

适配器未能获取引用时，引用只剩 `<quote id/>`；Entari 会再尝试 `message.get`，失败时由
`otae_bot/pipeline/quote_fallback.py` 让事件照常分发（记录 `[entari] quoted message fetch failed …`）。
合并转发未展开时只剩没有子元素的 `<message id forward="true"/>`。这两种情况 `/q` 照常回答问题，
只是不带引用内容，并记录一条 warning：

```text
[hyw] quoted message unavailable, answering without it: channel=875241970 quote=2|875241970|3969610 reason=引用的合并转发没有随事件展开
```

| `reason` | 含义 |
| --- | --- |
| `引用的消息没有随事件送达` | 引用是空的 `<quote id/>`，`message.get` 也未获取到 |
| `引用的合并转发没有随事件展开` | 被引用的合并转发没有子消息 |
| `读取出错：…` | 展开时出现意外异常 |

仅发送 `/q` 而未填写问题时，插件提示“没能读取引用的消息，请在 /q 后直接写出问题”。
引用的是自己的 HYW 回答时仍按引用 id 续聊，`/link` 也按引用 id 获取来源。

## 失败日志

模型失败（`[hyw] answer failed`）、出图失败（`[hyw] card render failed`）和其它异常（`[hyw] request failed`）
各记录一行 warning，例如：

```text
[hyw] answer failed: code=http_401 http_status=401 retryable=False chain=[FrontierError: 模型认证失败，请检查 API Key 或服务账号凭据。 <- AuthenticationError: Error code: 401 - Incorrect API key provided: <redacted>]
```

`code` / `http_status` 取自 Hyw-Frontier 的 `diagnostics`，或异常链上的 `code`、`status_code`、
`response.status_code`。`chain` 沿 `__cause__` / `__context__` 最多记录 6 层的类型与消息：
Hyw-Frontier 使用 `raise ... from None` 隐藏了 SDK 原始异常，但它仍在 `__context__` 里，真正的原因通常在这一层。
消息先脱敏再写入日志：`api_key` 与代理地址原文、`Bearer` / `Basic` 凭据、`Authorization` / `Cookie` /
`api_key` / `token` 等键值、URL 的查询串与用户信息、`sk-…`、`AIza…`、`ya29.…`、JWT 和私钥块均替换为 `<redacted>`。

本机若将 DNS 改写为 `198.18.0.0/15`，图片下载允许连接这一网段，仍拒绝局域网地址。
