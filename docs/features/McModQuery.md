# Minecraft 模组查询（plugins/McModQuery）

本插件基于 **本地中英别名表 + Modrinth 官方 API + MCIM 镜像（中文摘要与 CurseForge 独占模组）** 查询 Minecraft 模组，并通过 Afterglow Frame 输出 **Minecraft 群系融合风（方案 B）** 高清信息卡；出图服务不可用时自动降级为纯文本摘要。

## 命令

群聊、私聊均可使用，无权限要求。

| 命令 | 别名 | 说明 |
| --- | --- | --- |
| `/mod <模组名>` | `/模组` | 支持带空格的中英文名与简称；精确命中别名或项目 slug 时直接返回**详情卡**，模糊检索返回前 3 条**搜索列表卡** |
| `/mod <模组名> <数量>` | `/模组` | 指定返回数量（1–10）；数量为 `1` 时直接返回详情卡，`2–10` 返回列表卡 |

> 原 `/资料` 指令因 MC 百科 `robots.txt` 禁止抓取 `/s` 已下线。

## 卡片与数据策略

- **搜索列表卡**随昼夜自动切换 Minecraft 群系顶图（复用 `assets/image/minecraft_plugin/biomes/`），展示模组图标、中英文名、MCIM 中文摘要（无翻译时回退英文原文）、彩色加载器标签、实际支持的 MC 正式版本、下载量与来源标识。
- **详情卡**优先读取模组自带画廊精选图（`gallery` `featured: true` / 首图）无缝融底，无画廊图或获取图片失败时回退昼夜群系背景；卡面包含中英双语一句话摘要、核心数据栏、**模组介绍**区块、兼容与环境矩阵（全量列出所有支持的正式版本，多行自动换行）、最多 2 张实机截图预览与项目地址。
- **模组介绍**优先使用本地别名表内置简述，否则按规则清洗 Modrinth 正文（去除赞助广告、Patrons 名单、HTML/iframe 与徽章）。插件支持可选配置腾讯云 TMT 或微软 Azure 免费机器翻译，结合参考 `CFPAOrg/Glossary`（CC BY-NC-SA 4.0）的两层**术语表**保护，并以正文内容 SHA-256 哈希建立 SQLite LRU 缓存（简介未修改时不重复翻译，修改后自动刷新）。

## 配置

配置项见 `entari.example.yml` 中的 `plugins.McModQuery` 段（全部提供零配置默认值，机器翻译默认关闭）：

- `mcim_enabled` / `mcim_user_agent` 控制 MCIM 镜像开关与固定 UA（上线前需在 `mcmod-info-mirror/mcim-rust-api#12` 登记），`modrinth_user_agent` 指定访问 Modrinth 官方 API 的标识。
- `alias_files` / `glossary_files` 可选挂载外部 JSON/CSV 模组映射表与 CFPAOrg TSV/JSON 术语表。
- `translate_provider` 可选 `none`（默认）/ `tencent`（配合 `tencent_secret_id`、`tencent_secret_key`、`tencent_region`）/ `azure`（配合 `azure_translator_key`、`azure_translator_region`），对应密钥存放于 `.env`（见 `.env.example`）；`translate_cache_path` 与 `translate_cache_max_entries`（默认 `2000`）控制翻译缓存路径与最大保留条数。

## 数据

- `plugins/McModQuery/assets/aliases.json` 为内置常用中英模组别名表。
- `plugins/McModQuery/assets/glossary.json` 为内置 Minecraft 术语保护表（参考 `CFPAOrg/Glossary`，CC BY-NC-SA 4.0）。
- `data/mcmod_translate_cache.sqlite3` 为启用正文机器翻译时的内容哈希 LRU 缓存（可安全删除重建）。
