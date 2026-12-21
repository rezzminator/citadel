"""The invented call shipped with the page is written in the engine's event contract."""

import json
from pathlib import Path

from citadel import events

FIXTURE = Path(__file__).parent.parent / "page" / "fixtures" / "journal.jsonl"


def test_every_line_of_the_page_fixture_is_an_event_of_the_contract():
    rows = [json.loads(line) for line in FIXTURE.read_text().splitlines()]
    assert len(rows) == 310, f"{FIXTURE} holds {len(rows)} events, expected 310"
    assert [row["seq"] for row in rows] == list(range(1, 311))
    assert all(a["t"] <= b["t"] for a, b in zip(rows, rows[1:])), f"{FIXTURE}: time runs backwards"
    for row in rows:
        fields = {name: value for name, value in row.items() if name not in ("seq", "t", "kind")}
        made = events.make(row["kind"], **fields)
        assert {"seq": row["seq"], "t": row["t"], **made} == row, f"{FIXTURE} seq {row['seq']}"
