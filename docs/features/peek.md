# 窥视（plugins/peek）

本插件向群内登记的远程 HTTP 服务请求 `<地址>/screenshot`，并将返回的桌面截图发送到群内。远程服务需自行部署，不包含在本仓库内。

## 命令

| 命令 | 别名 | 说明 | 权限 |
| --- | --- | --- | --- |
| `/peek [昵称]` | `/窥视` | 获取截图；不带昵称时使用本群默认目标 | 本群须在白名单内，否则不回复 |
| `/add_whitelist <群号>` | `/添加白名单`、`/add_whitelist_group` | 将群加入白名单 | 超级用户 |
| `/add_peek <昵称> <http地址>` | `/添加窥视` | 登记目标（先试连 `/screenshot`）；本群第一个目标自动设为默认 | 超级用户，群内 |
| `/del_peek <昵称>` | `/删除窥视` | 删除目标 | 超级用户，群内 |
| `/set_default_peek <昵称>` | `/设置默认窥视` | 设置默认目标 | 超级用户，群内 |

地址必须以 `http://` 或 `https://` 开头。截图请求超时为 5 秒。

## 配置

无。超级用户读取 `basic.superusers`。

## 数据

`data/peek/state.json` 保存 `white_list`（群号列表）以及各群的 `peek_list` 与 `def_peek_path`。旧版 `configs/peek/config.json` 由 `scripts/convert_config.py` 迁移。

## 已知问题

- `/add_peek`、`/set_default_peek` 的格式提示中 `<…>` 会被当作消息元素解析，导致尖括号内容丢失（见 [帮助](help_plugin.md) 的已知问题）。
