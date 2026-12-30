# Minecraft 服务器（plugins/minecraft_plugin）

本插件按群保存 Minecraft Java 服务器，查询状态与在线玩家，定时播报开关服和玩家进出，并统计玩家在线时长。用户说明见 `/help mc`（见 [帮助](help_plugin.md)）。

## 命令

群聊和私聊均可使用（私聊时以用户 ID 作为分组键），无权限要求。

| 命令 | 别名 | 说明 |
| --- | --- | --- |
| `/ping [名称/昵称/地址]` | `/Ping`、`/PING`、`/p`、`/P` | 不带参数时查询本群全部已存服务器；参数不是已存服务器时按地址直接查询 |
| `/pinglist` | `/Pinglist`、`/ping_list`、`/pl`、`/PL`、`/服务器列表` | 已存服务器列表（文字） |
| `/addserver <名称> <地址>` | `/Addserver`、`/add_server`、`/as`、`/添加服务器` | 保存服务器 |
| `/removeserver <名称>` | `/Removeserver`、`/remove_server`、`/rs`、`/delserver`、`/del_server`、`/ds`、`/删除服务器` | 删除服务器 |
| `/addservernickname <名称> <昵称>` | `/asnn`、`/asn`、`/添加服务器昵称` | 追加昵称（可多个） |
| `/removeservernickname <名称>` | `/rsnn`、`/rsn`、`/删除服务器昵称` | 清空昵称 |
| `/updateservername <名称> <新名称>` | `/usn`、`/un`、`/editname`、`/修改服务器名称` 等 | 修改名称 |
| `/updateserveraddress <名称> <新地址>` | `/usa`、`/ua`、`/editaddress`、`/修改服务器地址` 等 | 修改地址 |
| `/addbroadcast <名称> [地址]` | `/Addbroadcast`、`/add_broadcast`、`/ab`、`/添加播报服务器` | 加入播报；未保存的服务器需附带地址 |
| `/removebroadcast <名称>` | `/Removebroadcast`、`/remove_broadcast`、`/rb`、`/删除播报服务器` | 移出播报 |
| `/updatebroadcastname <名称> <新名称>` | `/ubn`、`/ebn`、`/修改播报服务器名称` 等 | 修改播报名称 |
| `/updatebroadcastaddress <名称> <新地址>` | `/uba`、`/ub`、`/eba`、`/修改播报服务器地址` 等 | 修改播报地址 |
| `/broadcastlist` | `/Broadcastlist`、`/broadcast_list`、`/bl`、`/BL`、`/播报服务器列表` | 播报列表和当前间隔 |
| `/broadcastinterval [时间 / reset]` | `/Broadcastinterval`、`/broadcast_interval`、`/bi`、`/BI`、`/播报间隔` | 查看或设置本群播报间隔，60 秒到 24 小时；`reset`/`default`/`默认`/`重置` 恢复默认 |
| `/online [服务器] [-a]` | `/Online`、`/ol`、`/在线`、`/排行榜`、`/rank` | 在线时长排行图，默认前 10，`-a` 全部 |

完整别名见 `plugins/minecraft_plugin/handlers.py` 的命令定义段。

## 卡片渲染

服务器列表、在线玩家与在线时长排行榜由 `plugins/minecraft_plugin/rendering/mc_cards.py` 经 Afterglow Frame 的 `render-server` 渲染，画布为 740 逻辑宽，全图采用本地 `Minecraft AE` 像素字体（`assets/font/mc.ttf`），无需发起字体请求：

- 卡片顶部随当前时段自动切换五种 Minecraft 体素群系景观（早晨樱花林、午后平原、傍晚日落森林、夜间按整点交替雪峰极光与繁茂洞穴），并与对应色调底板平滑衔接。
- 服务器卡片将服务端核心与游戏版本分栏展示，展开 JSON 格式 MOTD 的色彩片段；信号格、服务器图标与本地像素头像均作为缓存后的 `data:` 地址内联。
- 在线玩家卡片在短预算内为正版玩家获取皮肤头像，未获取到或离线玩家继续使用确定性本地像素头像；`render-server` 不可用时提示稍后再试。

## 配置

`plugins.minecraft_plugin.broadcast_interval` 设置全局默认播报间隔秒数，默认值为 300；各群可使用 `/broadcastinterval` 覆盖。

## 数据

`data/minecraft_plugin/data.json`（经 `Plugin_Data` 读写）按群、按地址保存服务器名、昵称列表、是否播报及玩家累计在线时长。

## 定时播报

定时任务每 30 秒检查一次，只处理到达各自播报间隔的群。开服、关服、玩家加入或离开时经 `deliver` 发送到群；发送失败的群退避重试，未发出的变化下次补发。异常摘要私聊发送给 `basic.superusers` 的第一个账号；未配置时回退至代码中硬编码的 QQ 号（`broadcast.py:34`）。

## 已知问题

- `/broadcastinterval 10`（纯数字）会被拒绝并回复“时间格式错误”，尽管提示说明纯数字按分钟处理：正则不带单位时 `group(2)` 为 `None`，而代码仅识别 `""`（`handlers.py` 的 `_parse_interval_seconds`）。`10m`、`600s` 可正常使用。
- `/pinglist` 会将昵称按 Python 列表原样显示，如 `生存服 (['主服'])`：昵称存储为列表，代码直接将其拼接进字符串（`handlers.py` 的 `handle_ping_list_command`）。
- 各命令格式提示中的 `<…>` 会被当作消息元素解析，导致尖括号内容丢失（原因见 [帮助](help_plugin.md) 的已知问题）。
