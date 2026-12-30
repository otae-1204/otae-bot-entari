# 配置

## 文件与分工

| 文件 | 内容 | 纳入 Git |
|---|---|---|
| `entari.yml` | 全部设置，含连接、前缀、管理员、核心与插件设置。模板为 `entari.example.yml`，每项带说明与默认值 | 否 |
| `.env` | 只存放密钥（令牌、API Key、Cookie、凭据加密密钥）。模板为 `.env.example` | 否 |

- `entari.yml` 使用 `"${{ env.名字 :- }}"` 引用 `.env` 中的同名变量；真实环境变量优先于 `.env`。占位符必须带引号；`:-` 使未设置的变量取空字符串（插件提示“未配置”）。
- `.env` 的值中不能出现 `${`（python-dotenv 会展开）。
- 程序不写入配置文件，启动时将 `entari.yml` 复制到 `.runtime/entari.yml` 再加载；修改后重启生效。

## 段落

| 段 | 归属 | 读取 |
|---|---|---|
| `basic:` | Entari：`network`（连接）、`prefix`、`superusers`、`log`、`ignore_self_message` | Entari；`superusers` 下所有平台的 ID 合并成一份管理员名单（`otae_bot.config.settings.Config.SUPERUSERS`） |
| `otae:` | 核心设置：`llm`、`http_asset`、`http_cache`、`browser`、`render`、`media`、`auto_signin`、`accounts`、`help_cache_path` | `core_settings()`，模型 `otae_bot/config/core.py` |
| `plugins: plugins.<目录名>:` | 各插件设置 | `plugin_settings("<目录名>", 模型)` |
| `plugins: server:` | 进程内 OneBot 11 或 QQ 官方 WebSocket 接入 | `otae_bot/boundary`，见 [连接](connections.md) |

插件设置是 `otae_bot.config.model.Settings` 的子类，定义在插件目录内（如 `plugins/bilibilibot/config.py`），每项有默认值和一句说明。值无法转换或引用的变量未设置（不带 `:-`）时，系统采用默认值并记录一条警告 `[config] <段>.<键> … using the default`，不打印值。

## 账号能力

在 `otae.accounts` 中为每个受限账号单独配置一项。系统优先按 `平台:self_id` 精确匹配，其次匹配单独的 `self_id`。完整示例见 [连接](connections.md)。

| 字段 | 默认值 | 何时调整 |
|---|---|---|
| `id` | 必填 | 填写登录账号标识，例如 `qq:<机器人用户ID>`。同一标识只保留第一项 |
| `name` | 空字符串 | 填写便于区分的账号备注，会用于关联摘要 |
| `user_id_scope` | `platform` | 同一平台的账号共享用户 ID 时使用默认值。每个应用独立分配 OpenID 时设为 `account`，按机器人 `self_id` 隔离关联和互动成员记录 |
| `proactive` | `true` | QQ 官方机器人设为 `false`，只允许会话内被动回复 |
| `links` | `allow` | 文本链接受限时使用 `rewrite`，将未放行域名中的点替换为“·” |
| `link_allowlist` | `[]` | 配合 `rewrite` 填写允许保留的域名，如 `["example.com"]` 同时放行其子域名。绑定流程需要打开的授权链接应先确认可用 |
| `files` | `true` | 账号无法发送附件时设为 `false`，AKEGF 导出也会提示不可用 |
| `qr_login` | `auto` | 终末地国服扫码绑定仅对 QQ 官方机器人开放。`auto` 随接入端能力开启，`deny` 可按账号关闭。`allow` 也只对支持扫码的官方机器人生效 |
| `quote_reply` | `quote` | 默认引用菜单回复。接入端无法提供引用时使用 `next`，由原会话的同一用户发送下一条消息 |

首次使用前确定 `user_id_scope`。切换范围后，新消息会按新作用域查找关联和成员，旧记录仍在原作用域。旧版指令历史缺少作用域时，仅在同平台能确定唯一作用域的情况下并入本群互动样本。

QQ 官方应用的 `QQBOT_APP_ID_n` 和 `QQBOT_SECRET_n` 由 `entari.yml` 引用。将每处 `n` 改为对应编号，例如 `QQBOT_APP_ID_1` 和 `QQBOT_SECRET_1`。管理员名单按平台收到的原始用户 ID 填写。关联个人账号后如需授予另一端管理权限，单独将该端用户 ID 加入 `basic.superusers`。

## 进程环境变量（例外）

以下变量由第三方或 vendored 代码直接从进程环境读取，写入 `.env` 即可；启动时若进程环境中未设置，程序会从 `.env` 补充载入（`otae_bot/config/settings.py` 的 `PROCESS_ENV`）：

`HTTP_PROXY`、`HTTPS_PROXY`、`NO_PROXY`、`SSL_CERT_FILE`、`SSL_CERT_DIR`、`GOOGLE_APPLICATION_CREDENTIALS`、`GOOGLE_API_KEY`、`GEMINI_API_KEY`、`JINA_API_KEY`、`PARALLEL_API_KEY`、`HYW_FRONTIER_HOME`、`HYW_OPENCODE_SESSION`、`HYW_RETRY_ATTEMPTS`、`HYW_RETRY_BASE_DELAY`、`HYW_RETRY_MAX_DELAY`、`HYW_RETRY_BUDGET`。

Entari 自己的 `ENVIRONMENT`、`ENTARI_CONFIG_FILE`、`ENTARI_CONFIG_EXTENSION` 也留在 `.env`。

## 从旧配置转换（`scripts/convert_config.py`）

旧部署的设置均在 `.env` 中，另有 `configs/*/config.json`。脚本仅使用标准库，在部署目录（或 `--root <目录>`）中执行：

```powershell
.venv\Scripts\python.exe -X utf8 scripts\convert_config.py            # 预演：只列键名与去处，不打印值，不写文件
.venv\Scripts\python.exe -X utf8 scripts\convert_config.py --apply    # 执行
.venv\Scripts\python.exe -X utf8 scripts\convert_config.py --rollback # 回滚
```

脚本读取 `.env`、`configs/`（不存在时查找 `configs.legacy/`）以及旧 `entari.yml`（优先读取 `entari.legacy.yml`，仅提取 `prefix`、`log`、`ignore_self_message`；需已安装 ruamel.yaml，否则使用旧默认值）。

`--apply` 执行的操作：

- 若 bot 正在运行（`.runtime/bot.lock` 被占用），脚本拒绝执行；
- 将 `.env`、`entari.yml` 备份为 `*.bak-<时间>`；
- 写入新的 `entari.yml` 和只含密钥的 `.env`；
- 将 `configs/peek/config.json`（运行时数据）复制到 `data/peek/state.json`，目标已存在则不覆盖；
- 将 `configs/` 重命名为 `configs.bak-<时间>`（`configs.legacy/` 保持不动）；
- 再次执行时若检测到 `.env` 已是新格式，则直接退出，不做改动。

预演报告需核对以下几处：

- 未识别的键原样保留在新 `.env` 的“未识别”段；旧版即未读取的键（`MCSM_PANEL_URL`、`MCSM_API_KEY`、`MCSM_GROUP_WHITELIST`、`NICKNAME`、`COMMAND_START`）和已归档插件的 `GROKBOT_*` 保留在“不再读取”段，确认无用后可删除。
- 无插件读取的 `configs/` 内容写入 `entari.yml` 末尾的注释。
- 脚本会列出旧 `SATORI_CLIENTS` 条目中本版不再读取的连接字段（如 `onebot_url`、`onebot_token`），这些字段不会写入新配置；条目端口为 443 时写入 `secure: true` 并附说明。其余情况需要 wss 时（如 Ir 面板），手动在 `basic.network` 条目中添加 `secure: true`。

执行 `--rollback` 时，若 bot 正在运行则拒绝执行；脚本将最新的 `.env.bak-*`、`entari.yml.bak-*` 复制回原位（当前文件重命名为 `*.bak-<时间>-converted`），在 `configs/` 不存在时从最新的 `configs.bak-*` 恢复，并将 `data/peek/state.json` 复制回 `configs/peek/config.json`。回滚后须切回旧版代码方可使用。

### 旧变量与新位置

下表中“`.env`”表示仍保留在 `.env` 中的密钥，由 `entari.yml` 对应项通过占位符引用。

| 旧变量 | 新位置 |
|---|---|
| `SATORI_CLIENTS` | `basic.network`，每条一个 `type: ws`（`host`/`port`/`path`）；令牌 → `.env` `SATORI_TOKEN_n`。旧 `.env` 两个列表都没设时，生成一条 `localhost:5500` |
| `ONEBOT_CLIENTS` | `plugins.server.adapters`（`endpoint`）；令牌 → `.env` `ONEBOT_TOKEN_n`，键名 `access_token` |
| `SUPERUSERS` | `basic.superusers.qq`（未设置时写入旧版默认值） |
| `LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL` | `.env` / `otae.llm.base_url` / `otae.llm.model` |
| `OTAE_HTTP_ASSET_*` | `otae.http_asset.*`（小写，去前缀）；`PROXY` 含账号密码时放入 `.env` |
| `OTAE_BROWSER_CONCURRENCY` | `otae.browser.concurrency` |
| `OTAE_HTTP_{API,TABLE,I18N,ASSET}_CACHE_MIB`、`OTAE_HTTP_ASSET_LARGE_ENTRY_KIB` | `otae.http_cache.{api,table,i18n,asset}_mib`、`otae.http_cache.asset_large_entry_kib` |
| `OTAE_PUBLIC_{IMAGE,TABLE}_CACHE_{PATH,MIB}` | `otae.http_cache.public_{image,table}_{path,mib}` |
| `OTAE_HELP_CACHE_PATH` | `otae.help_cache_path` |
| `ENDFIELD_CREDENTIAL_KEY` | `.env`，`plugins.endfield.credential_key` |
| `ENDFIELD_GACHA_{LAYOUT,FORWARD_ABOVE,SHOW_STANDARD,RERUN_SIDE}`、`GACHA_SHOW_STANDARD` | `plugins.endfield.gacha_{layout,forward_above,show_standard,rerun_side}`（两个 `SHOW_STANDARD` 都有值时取 `ENDFIELD_` 的） |
| `ARKNIGHTS_CREDENTIAL_KEY` | `.env`，`plugins.arknights.credential_key` |
| `HYW_API_KEY` | `.env`，`plugins.hyw.api_key` |
| `HYW_CONFIG_SOURCE`、`HYW_BASE_URL`、`HYW_MODEL`、`HYW_CREDENTIALS_FILE`、`HYW_VERTEX_*`、`HYW_PROXY`、`HYW_SEARCH_*`、`HYW_READER_ENGINE`、`HYW_RENDER*`、`HYW_MAX_*`、`HYW_TIMEOUT`、`HYW_REQUEST_TIMEOUT`、`HYW_REASONING_MODE`、`HYW_HOME` | `plugins.hyw.*`（小写，去前缀）；`HYW_PROXY`、`HYW_SEARCH_PROXY` 含账号密码时放入 `.env`。其他 `HYW_*` 不在此列：`HYW_RETRY_*`、`HYW_FRONTIER_HOME`、`HYW_OPENCODE_SESSION` 见下一行，其余归入“未识别”段 |
| `HYW_RETRY_*`、`HYW_FRONTIER_HOME`、`HYW_OPENCODE_SESSION`、`HTTP_PROXY`、`HTTPS_PROXY`、`NO_PROXY`、`SSL_CERT_FILE`、`SSL_CERT_DIR`、`GOOGLE_APPLICATION_CREDENTIALS`、`GOOGLE_API_KEY`、`GEMINI_API_KEY`、`JINA_API_KEY`、`PARALLEL_API_KEY` | 仍在 `.env`（进程环境变量，见上文） |
| `GROKBOT_*` | 不再读取（插件已归档）；保留在 `.env` 的“不再读取”段 |
| `STEAM_API_KEYS` / `STEAM_API_KEY` / `STEAM_LLM_API_KEY` | `.env`，`plugins.steamInfo.api_keys` / `api_key` / `llm_api_key` |
| `STEAM_{REQUEST_INTERVAL,DISABLE_BROADCAST_ON_STARTUP,LLM_BASE_URL,LLM_MODEL}` | `plugins.steamInfo.{request_interval,disable_broadcast_on_startup,llm_base_url,llm_model}` |
| `MCSM_DEPLOY_LARGE_PACKAGE_MB` | `plugins.mcsm.deploy_large_package_mb` |
| `MC_BROADCAST_INTERVAL` | `plugins.minecraft_plugin.broadcast_interval` |
| `BILI_SESSDATA` / `BILI_BUVID3` / `BILI_DM_IMG_LIST` / `BILI_DM_IMG_STR` / `BILI_DM_COVER_IMG_STR` | `.env`，`plugins.bilibilibot.{sessdata,buvid3,dm_img_list,dm_img_str,dm_cover_img_str}` |
| `BILI_RSSHUB_BASE_URLS` / `BILI_LOTTERY_FILTER_UIDS` / `BILI_LIVE_BATCH` | `plugins.bilibilibot.rsshub_base_urls`（逗号分隔转列表）/ `lottery_filter_uids`（原样，空串即关闭过滤）/ `live_batch` |
| `RADAR_*` | `plugins.radar.*`（小写，去前缀）；`RADAR_PROXY` 含账号密码时放入 `.env` |
| `TIBO_RADAR_*` | `plugins.tibo_radar.*`（小写，去前缀） |
| `configs/peek/config.json` | `data/peek/state.json`（运行时数据） |

`RADAR_*`、`TIBO_RADAR_*`、`OTAE_HTTP_ASSET_*` 仅转换脚本已定义的键（`scripts/convert_config.py` 的 `RULES`），未识别的归入“未识别”段。值无效（如数字字段填写了文字）时省略该项，新配置采用默认值，与旧版行为一致。插件文档中出现的旧变量名按上表对应。
