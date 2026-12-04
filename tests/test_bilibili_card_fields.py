"""BiliCard 的多图、转发与附加条目字段：解析、持久化与旧队列行兼容。"""

from __future__ import annotations

import json
import sys
from dataclasses import asdict
from types import SimpleNamespace

import pytest

from tests.support.loaders import _load_bili_new_module, _load_in_package


@pytest.fixture(scope="module")
def bili():
    api = _load_bili_new_module("api")
    package = api.__name__.split(".", 1)[0]
    return SimpleNamespace(
        api=api,
        mapping=sys.modules[package + ".api.mapping"],
        models=sys.modules[package + ".models"],
        notifier=_load_in_package(package, "notifier"),
        lottery=sys.modules[package + ".lottery_filter"],
        detect=_load_in_package(package, "detect"),
    )


def _item(*, item_type="DYNAMIC_TYPE_DRAW", desc="正文", major=None, additional=None, orig=None):
    item = {
        "id_str": "100",
        "type": item_type,
        "modules": {
            "module_author": {"pub_ts": 1700000000, "name": "UP", "face": "https://i0.hdslb.com/face.jpg"},
            "module_dynamic": {
                "desc": {"text": desc} if desc is not None else None,
                "major": major,
                "additional": additional,
            },
        },
    }
    if orig is not None:
        item["orig"] = orig
    return item


def _card(bili, item):
    return bili.mapping.dynamic_item_to_card(item, "123")


# --- 旧队列行 ------------------------------------------------------------------

# 改版前写进 outbox 的 card_json：没有任何新字段，转发原文拼在 description 里。
LEGACY_CARD_JSON = json.dumps(
    {
        "card_type": "dynamic",
        "title": "今晚八点准时冲这个",
        "author": "花园电台",
        "subtitle": "",
        "description": "今晚八点准时冲这个\n\n// 转发：原动态正文",
        "cover_url": "",
        "avatar_url": "",
        "url": "https://t.bilibili.com/1",
        "badge": "DYNAMIC",
        "uid": "123",
        "room_id": "",
        "item_id": "1",
        "published_at": 1700000000,
        "live_started_at": 0,
        "live_duration_seconds": None,
        "live_dynamic": False,
        "lottery_reason": "",
    },
    ensure_ascii=False,
)


def test_legacy_outbox_card_json_still_loads(bili):
    row = bili.models.OutboxRow(
        1, "dynamic:123:1", "dynamic", "123", "dynamic", "group", "900", LEGACY_CARD_JSON, 0
    )
    for card in (row.card(), bili.notifier._card_from_row(row)):
        assert card.title == "今晚八点准时冲这个"
        assert card.description.endswith("// 转发：原动态正文")
        assert card.image_urls == [] and card.image_count == 0
        assert card.forward is None and card.attachment is None


def test_card_json_ignores_unknown_keys(bili):
    data = json.loads(LEGACY_CARD_JSON)
    data["some_future_field"] = {"x": 1}
    card = bili.models.BiliCard.from_dict(data)
    assert card.card_type == "dynamic"


def test_new_fields_survive_the_outbox_round_trip(bili):
    models = bili.models
    card = models.BiliCard(
        "dynamic",
        "标题",
        image_urls=["https://a/1.jpg", "https://a/2.jpg"],
        image_count=12,
        forward=models.BiliForward(author="原作者", kind="投稿视频", title="原标题", cover_url="https://a/c.jpg"),
        attachment=models.BiliAttachment("vote", tag="动态投票", title="投票", options=["甲", "乙"]),
    )
    restored = models.BiliCard.from_json(json.dumps(asdict(card), ensure_ascii=False))
    assert restored == card
    assert isinstance(restored.forward, models.BiliForward)
    assert isinstance(restored.attachment, models.BiliAttachment)


# --- 多图 ------------------------------------------------------------------------


@pytest.mark.parametrize("count", [1, 2, 4, 9, 12])
def test_draw_keeps_up_to_nine_images_and_the_total(bili, count):
    major = {
        "type": "MAJOR_TYPE_DRAW",
        "draw": {"items": [{"src": f"//i0.hdslb.com/{index}.jpg"} for index in range(count)]},
    }
    card = _card(bili, _item(major=major))
    assert card.image_count == count
    assert len(card.image_urls) == min(count, 9)
    assert card.image_urls[0] == "https://i0.hdslb.com/0.jpg"
    assert card.cover_url == card.image_urls[0]


def test_opus_pictures_and_title(bili):
    major = {
        "type": "MAJOR_TYPE_OPUS",
        "opus": {
            "title": "攻略一图流",
            "pics": [{"url": "https://i0.hdslb.com/a.jpg"}, {"url": "https://i0.hdslb.com/b.jpg"}],
            "summary": {"text": "正文"},
            "jump_url": "//www.bilibili.com/opus/100",
        },
    }
    card = _card(bili, _item(desc=None, major=major))
    assert card.title == "攻略一图流"
    assert card.image_urls == ["https://i0.hdslb.com/a.jpg", "https://i0.hdslb.com/b.jpg"]
    assert card.url == "https://www.bilibili.com/opus/100"


def test_video_dynamic_has_a_cover_but_no_image_list(bili):
    major = {"type": "MAJOR_TYPE_ARCHIVE", "archive": {"title": "视频", "cover": "https://c/v.jpg"}}
    card = _card(bili, _item(major=major))
    assert card.cover_url == "https://c/v.jpg"
    assert card.image_urls == [] and card.image_count == 0


# --- 标题 / 封面兜底 ------------------------------------------------------------------


def test_live_rcmd_takes_room_title_and_cover(bili):
    content = {"live_play_info": {"title": "试试新麦", "cover": "https://c/live.jpg", "room_id": 5}}
    major = {"type": "MAJOR_TYPE_LIVE_RCMD", "live_rcmd": {"content": json.dumps(content)}}
    card = _card(bili, _item(item_type="DYNAMIC_TYPE_LIVE_RCMD", desc=None, major=major))
    assert (card.title, card.cover_url) == ("试试新麦", "https://c/live.jpg")
    assert card.url == "https://live.bilibili.com/5"
    assert card.live_dynamic


@pytest.mark.parametrize("major_type,key", [
    ("MAJOR_TYPE_PGC", "pgc"),
    ("MAJOR_TYPE_MUSIC", "music"),
    ("MAJOR_TYPE_COMMON", "common"),
])
def test_share_majors_fall_back_to_their_title_and_cover(bili, major_type, key):
    major = {"type": major_type, key: {"title": "分享标题", "cover": "//c/x.jpg", "jump_url": "//x/y"}}
    card = _card(bili, _item(desc=None, major=major))
    assert (card.title, card.cover_url) == ("分享标题", "https://c/x.jpg")
    # 链接仍指向动态本身，不改变去重键。
    assert card.url == "https://t.bilibili.com/100"
    assert card.item_id == "100"


# --- 转发 ------------------------------------------------------------------------


def test_forward_keeps_the_comment_and_quotes_the_original(bili):
    orig = _item(
        item_type="DYNAMIC_TYPE_AV",
        desc="投稿了视频",
        major={"type": "MAJOR_TYPE_ARCHIVE", "archive": {"title": "PV 公开", "cover": "https://c/pv.jpg", "jump_url": "//b/BV1xx411c7mD"}},
    )
    orig["modules"]["module_author"]["name"] = "官方号"
    card = _card(bili, _item(item_type="DYNAMIC_TYPE_FORWARD", desc="一起看", orig=orig))
    assert card.description == "一起看"
    assert "转发" not in card.description
    forward = card.forward
    assert (forward.author, forward.kind, forward.title, forward.text) == ("官方号", "投稿视频", "PV 公开", "投稿了视频")
    assert forward.cover_url == "https://c/pv.jpg"
    assert forward.url == "https://b/BV1xx411c7mD"
    assert not forward.deleted
    # 转发本身没有配图，原动态的封面只在引用卡上。
    assert card.cover_url == "" and card.image_urls == []


def test_forward_of_a_deleted_dynamic(bili):
    orig = {
        "id_str": "9",
        "type": "DYNAMIC_TYPE_NONE",
        "modules": {"module_dynamic": {"major": {"type": "MAJOR_TYPE_NONE", "none": {"tips": "源动态已被作者删除"}}}},
    }
    card = _card(bili, _item(item_type="DYNAMIC_TYPE_FORWARD", desc="可惜", orig=orig))
    assert card.forward is not None and card.forward.deleted
    assert card.description == "可惜"


def test_plain_dynamic_is_not_a_forward(bili):
    assert _card(bili, _item()).forward is None


def test_queued_forward_lottery_is_still_suppressed(bili):
    models = bili.models
    card = models.BiliCard(
        "dynamic", "看看", description="看看", uid="1",
        forward=models.BiliForward(author="某号", text="关注+转发抽送月卡"),
    )
    assert bili.lottery.suppress_dynamic(card, uids=frozenset({"1"}))


# --- 附加条目 ------------------------------------------------------------------------


def test_live_reservation_strip(bili):
    additional = {
        "type": "ADDITIONAL_TYPE_RESERVE",
        "reserve": {"title": "前瞻陪看", "stype": 2, "desc1": {"text": "预计今天 19:30 直播"}, "desc2": {"text": "1.8万人预约"}},
    }
    attachment = _card(bili, _item(additional=additional)).attachment
    assert (attachment.kind, attachment.tag, attachment.title) == ("reserve", "直播预约", "前瞻陪看")
    assert attachment.meta == "预计今天 19:30 直播  ·  1.8万人预约"


def test_vote_strip_lists_options_only_when_given(bili):
    additional = {"type": "ADDITIONAL_TYPE_VOTE", "vote": {"desc": "开场曲", "join_num": 3420}}
    attachment = _card(bili, _item(additional=additional)).attachment
    assert (attachment.kind, attachment.title, attachment.meta) == ("vote", "开场曲", "3,420 人参与")
    assert attachment.options == []
    additional["vote"]["options"] = [{"desc": "甲"}, {"desc": "乙"}, "丙"]
    assert _card(bili, _item(additional=additional)).attachment.options == ["甲", "乙", "丙"]


def test_common_and_goods_strips(bili):
    common = {"type": "ADDITIONAL_TYPE_COMMON", "common": {"head_text": "相关游戏", "title": "终末地", "desc1": "策略", "desc2": ""}}
    attachment = _card(bili, _item(additional=common)).attachment
    assert (attachment.kind, attachment.tag, attachment.title, attachment.meta) == ("common", "相关游戏", "终末地", "策略")
    goods = {
        "type": "ADDITIONAL_TYPE_GOODS",
        "goods": {"head_text": "UP主的推荐", "items": [{"name": "手办", "price": "¥199"}, {"name": "挂件", "price": "¥29"}]},
    }
    attachment = _card(bili, _item(additional=goods)).attachment
    assert (attachment.kind, attachment.title, attachment.meta) == ("goods", "手办", "¥199  ·  共 2 件商品")


def test_ugc_used_as_the_main_content_is_not_repeated_as_a_strip(bili):
    additional = {"type": "ADDITIONAL_TYPE_UGC", "ugc": {"title": "视频标题", "cover": "https://c/u.jpg"}}
    card = _card(bili, _item(desc="看这个", additional=additional))
    assert card.title == "视频标题" and card.attachment is None
    draw = {"type": "MAJOR_TYPE_DRAW", "draw": {"items": [{"src": "https://c/1.jpg"}]}}
    card = _card(bili, _item(desc="看这个", major=draw, additional=additional))
    assert card.attachment is not None and card.attachment.title == "视频标题"


# --- 开播卡带开播时间 ------------------------------------------------------------------


def test_live_on_card_carries_the_start_time(bili):
    models = bili.models
    target = models.TargetInfo("live", "123", name="主播", room_id="456")
    obs = models.LiveObservation("123", room_id="456", is_live=True, started_at=1000)
    _updated, events = bili.detect.detect_live(target, obs, 1300)
    assert events[0].card.card_type == "live_on"
    assert events[0].card.live_started_at == 1000
