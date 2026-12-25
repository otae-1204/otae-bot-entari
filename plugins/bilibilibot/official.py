"""游戏官方 B 站账号的采集约定。

官号的内容形态和普通 UP 主不一样：正文在 Opus 结构里、置顶旧动态会排在
最前、抽奖混在资讯里。这些约定集中在这里，避免散落在 api 与 poller 各处。
"""

from __future__ import annotations

# 终末地官号：动态订阅对它放宽条数限制，并按 Opus 结构校验正文。
ENDFIELD_OFFICIAL_UID = "1265652806"
# 明日方舟官号：动态 feed 需要显式请求 Opus 结构，否则图文动态只返回图片、正文为空。
ARKNIGHTS_OFFICIAL_UID = "161775300"
# 需要向动态 feed 请求 itemOpusStyle 的官号。
OPUS_FEED_UIDS = frozenset({ENDFIELD_OFFICIAL_UID, ARKNIGHTS_OFFICIAL_UID})
