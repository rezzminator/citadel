import json

import pytest

from citadel import keyboard

PS = "  1     0 /sbin/launchd\n 50     1 /Applications/Term.app/Contents/MacOS/term\n 60    50 -zsh\n 70    60 /opt/bin/herdr\n 80     1 /Applications/Other.app/Contents/MacOS/other\n"
PANES = [{"focused": False, "label": "beta"}, {"focused": True, "label": "alpha", "terminal_title_stripped": "title"}]


@pytest.mark.parametrize(
    ("idle", "front", "panes", "chat"),
    [
        (29_999_999_999, 50, PANES, ("alpha",)),
        (30_000_000_000, 50, PANES, None),  # his hands are off
        (1, 80, PANES, None),  # another app is in front
        (1, 50, [{"focused": True, "terminal_title_stripped": "title"}], ("title",)),
        (1, 50, [{"focused": True, "terminal_title_stripped": "title", "agent_session": {"value": "019f-a"}}], ("title", "019f-a")),
        (1, 50, "torn", None),
    ],
)
@pytest.mark.parametrize("pid", ['"pid"={}\n', "    bundleID=[ NULL ]\n    pid = {} !signalled type=[ NULL ]\n"])  # macOS prints either
def test_the_chat_he_types_in_is_the_focused_pane_of_the_front_terminal(monkeypatch, pid, idle, front, panes, chat):
    said = {
        "ioreg": f'    "HIDIdleTime" = {idle}\n',
        "lsappinfo front": "ASN:0x0-0x1:\n",
        "lsappinfo info": pid.format(front),
        "ps": PS,
        "herdr": json.dumps({"result": {"panes": panes}}),
    }
    monkeypatch.setattr(keyboard.sys, "platform", "darwin")
    monkeypatch.setattr(keyboard.shutil, "which", lambda name: name)
    monkeypatch.setattr(keyboard, "_run", lambda *command: said.get(command[0]) or said[" ".join(command[:2])])
    assert keyboard.chat_at() == chat
