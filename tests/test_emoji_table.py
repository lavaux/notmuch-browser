"""The Slack emoji table the UI loads (web/src/emoji-table.json, from scripts/emoji_table.mjs)."""

import json
from pathlib import Path

TABLE = json.loads((Path(__file__).parent.parent / "web/src/emoji-table.json").read_text())

# Standard names seen in a real Slack export, as Slack writes them.
SEEN = [
    "warning", "date", "+1", "-1", "star-struck", "man-facepalming", "page_with_curl",
    "slightly_smiling_face", "alarm_clock", "loudspeaker", "round_pushpin", "point_right",
    "point_up_2", "spiral_calendar_pad", "white_check_mark", "rotating_light", "tada", "x",
    "us", "top", "hand", "milky_way", "see_no_evil", "partying_face",
]


def emoji(name):
    entry = TABLE[name]
    return entry if isinstance(entry, str) else entry[0]


def test_the_names_slack_uses_are_known():
    missing = [name for name in SEEN if name not in TABLE]
    assert not missing


def test_known_values():
    assert emoji("warning") == "⚠️"
    assert emoji("date") == "\U0001f4c5"
    assert emoji("+1") == emoji("thumbsup") == "\U0001f44d"


def test_skin_tones_are_marked():
    assert TABLE["muscle"][1] == 1
    assert TABLE["man-facepalming"][1] == 1
    assert isinstance(TABLE["warning"], str)


def test_custom_workspace_names_are_absent():
    for name in ("zoom", "slides", "bouncing_euclid", "virtual-meeting"):
        assert name not in TABLE
