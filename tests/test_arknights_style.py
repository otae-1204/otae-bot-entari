"""Optional monthly attendance display uses real supplied data only."""
from __future__ import annotations

import importlib
import os
import sys
import tempfile
import types
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "arknights_style_test"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "plugins/arknights")]
sys.modules[PACKAGE] = package
importlib.import_module("otae_bot.config.paths")
_previous_cwd = Path.cwd()
with tempfile.TemporaryDirectory() as scratch:
    try:
        os.chdir(scratch)
        models = importlib.import_module(f"{PACKAGE}.models")
        cards = importlib.import_module(f"{PACKAGE}.rendering.cards")
        attendance = importlib.import_module(f"{PACKAGE}.rendering.attendance")
    finally:
        os.chdir(_previous_cwd)


def _role(**extra):
    return types.SimpleNamespace(nickname="合成博士", uid="****1234", server_label="官服",
                                 status="already", status_label="今日已签到", message="",
                                 rewards=(), **extra)


def _document(*roles) -> str:
    """The card's document as JSON (the Afterglow card: texts and image sources, not HTML)."""
    return attendance.attendance_document(models.AttendanceCardView(roles=tuple(roles))).model_dump_json(by_alias=True)


def _texts(*roles) -> str:
    import re

    return "|".join(re.findall(r'"(?:content|text)":"([^"]*)"', _document(*roles)))


def test_monthly_count_is_shown_only_when_known_and_valid():
    for count in (0, 8, 31):
        texts = _texts(_role(monthly_count=count))
        assert f"{count} 天" in texts
        assert "当月累签" in texts
    for extra in ({}, {"monthly_count": None}, {"monthly_count": -1}, {"monthly_count": 32},
                  {"monthly_count": True}, {"monthly_count": '<img src="bad">'}):
        assert "当月累签" not in _texts(_role(**extra))


def test_milestone_state_priority_and_missing_data():
    milestone = models.AttendanceMilestoneView
    role = models.AttendanceRoleView(
        nickname="合成博士", uid="****1234", status="already", monthly_count=8,
        milestones=(milestone(day=4, name="合成玉", count=100, done=True, available=True),
                    milestone(day=9, name="合成玉", count=200, done=False, available=False)),
    )
    texts = _texts(role)
    assert "累计第 9 天" in texts
    assert "已领取" in texts                      # done wins over available
    assert "还需签到 1 天" in texts
    assert "本月 9 日" not in texts
    missing = models.AttendanceRoleView(nickname="合成博士", uid="****1234", status="already")
    assert "合成玉里程碑" not in _texts(missing)


def test_available_and_completed_milestones_do_not_show_fake_distance():
    milestone = models.AttendanceMilestoneView
    for done, available, expected in ((False, True, "可领取"), (True, False, "已全部领取")):
        role = models.AttendanceRoleView(nickname="合成博士", uid="****1234", status="already", monthly_count=8,
            milestones=(milestone(day=9, name="合成玉", count=200, done=done, available=available),))
        texts = _texts(role)
        assert expected in texts
        assert "还需签到" not in texts


def test_missing_monthly_count_and_untrusted_milestone_name():
    role = models.AttendanceRoleView(nickname="合成博士", uid="****1234", status="already", milestones=(
        models.AttendanceMilestoneView(day=9, name='<img src="https://bad.invalid/x">',
                                       count=0, done=False, available=False),))
    document = _document(role)
    assert "还需签到" not in document
    assert "× 0" not in document
    assert "https://" not in document
    assert cards._URL_PLACEHOLDER in document


def test_client_milestone_contract_reaches_the_rendered_card():
    client = importlib.import_module(f"{PACKAGE}.client")
    result = client.AttendanceResult(status="already", message="今日已签到", monthly_count=8,
        milestones=(client.AttendanceMilestone(day=9, name="合成玉", count=200,
                                               done=False, available=False),))
    role = types.SimpleNamespace(nickname="合成博士", uid="10001234", masked_uid="****1234",
                                 channel_name="官服")
    texts = _texts(models.build_attendance_view(role, result))
    assert "累计第 9 天" in texts
    assert "合成玉 × 200" in texts
    assert "8 天" in texts


def test_daily_track_preserves_server_slots_including_non_prefix_progress():
    client = importlib.import_module(f"{PACKAGE}.client")
    payload = {"data": {"calendar": [
        {"type": "first", "done": True},
        {"type": "daily", "done": False},
        {"type": "daily", "done": True},
        {"type": "activity", "done": True},
        {"type": "daily", "done": False},
    ]}}
    progress = client.daily_checkin_progress(payload)
    assert progress == (False, True, False)
    result = client.AttendanceResult(
        status="already", message="今日已签到", monthly_count=1, daily_progress=progress,
        milestones=(client.AttendanceMilestone(2, "合成玉", 80, True, False),
                    client.AttendanceMilestone(3, "合成玉", 100, False, False)),
    )
    role = models.build_attendance_view(types.SimpleNamespace(nickname="博士", masked_uid="****1234"), result)
    # One cell per server day, signed from the server's flags, not a prefix of the count.
    looks = [attendance._cell_look(signed, {2: role.milestones[0], 3: role.milestones[1]}.get(day))
             for day, signed in enumerate(progress, 1)]
    assert looks[0]["background"] == "track"
    assert looks[1]["background"] == "accent"                 # claimed
    assert looks[2]["border"]["color"] == "neutral"           # pending
    texts = _texts(role)
    assert "80|/ 180" in texts
    assert "还需签到 2 天" in texts


def test_track_keeps_claimed_available_and_pending_states_distinct():
    milestone = models.AttendanceMilestoneView
    role = models.AttendanceRoleView(
        nickname="博士", uid="****1234", status="already", monthly_count=1, daily_progress=(True, False, False),
        milestones=(milestone(1, "合成玉", 80, True, True),
                    milestone(2, "合成玉", 100, False, True),
                    milestone(3, "合成玉", 120, False, False)),
    )
    looks = [attendance._cell_look(signed, item) for signed, item in zip(role.daily_progress, role.milestones)]
    assert looks[0] == {"background": "accent"}
    assert looks[1]["border"]["color"] == "accent"
    assert looks[2]["border"]["color"] == "neutral"
    texts = _texts(role)
    assert "可领取" in texts
    assert "还需签到" not in texts
    completed = replace(role, daily_progress=(True, True, True), monthly_count=3,
                        milestones=tuple(replace(item, done=True) for item in role.milestones))
    texts = _texts(completed)
    assert "已全部领取" in texts
    assert "300|/ 300" in texts
    failed = replace(role, status="failed")
    assert "合成玉里程碑" not in _texts(failed)


def test_invalid_or_missing_daily_calendar_never_invents_a_full_track():
    client = importlib.import_module(f"{PACKAGE}.client")
    for calendar in (None, [], [None], [{"type": "first", "done": True}],
                     [{"type": "daily", "done": 1}], [{"type": "daily", "done": True}] * 32):
        assert client.daily_checkin_progress({"data": {"calendar": calendar}}) == ()
    for progress in (None, [], "true", [1], [True] * 32):
        assert models.daily_progress_value(progress) == ()
    role = models.AttendanceRoleView(nickname="博士", uid="****1234", status="already", monthly_count=8,
                                    milestones=(models.AttendanceMilestoneView(9, "合成玉", 100),))
    texts = _texts(role)
    assert "累计第 9 天" in texts                 # the milestone list, no invented track
    assert "|1|" not in texts


def test_approved_icons_are_bundled_and_rendered_by_exact_reward_name():
    import base64
    import hashlib
    import json
    icons = importlib.import_module(f"{PACKAGE}.rendering.icons")
    manifest = json.loads((icons.ASSET_DIR / "manifest.json").read_text(encoding="utf-8"))
    assert len(manifest["items"]) == 12
    for item in manifest["items"]:
        content = (icons.ASSET_DIR / item["file"]).read_bytes()
        assert hashlib.sha256(content).hexdigest() == item["sha256"]
        assert icons.REWARD_ICON_IDS[item["name"]] == item["resource_id"]
        assert icons.reward_icon_url(item["name"]) == "data:image/png;base64," + base64.b64encode(content).decode("ascii")
    assert icons.reward_icon_url("../4003") == ""
    assert icons.reward_icon_url("https://example.com/4003.png") == ""
    role = models.AttendanceRoleView(nickname="测试", uid="****0001", status="success",
        rewards=tuple(models.AttendanceRewardView(name, 1) for name in icons.REWARD_ICON_IDS),
        daily_progress=(True, False),
        milestones=(models.AttendanceMilestoneView(2, "合成玉", 80),))
    document = _document(role)
    for name in icons.REWARD_ICON_IDS:
        assert f'"alt":"{name}"' in document
    assert all(src.startswith("data:image/png;base64,")
               for src in __import__("re").findall(r'"src":"([^"]*)"', document)
               if not src.startswith("data:image/svg"))
