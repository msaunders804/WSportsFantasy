"""Megan's hand-written takes for a game ("What we learned").

These are a person's words, kept in `takes.json` next to this file and never generated. A game
with no entry simply has no takes, and the page shows nothing in their place.
"""

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

TAKES_PATH = Path(__file__).parent / "takes.json"


@dataclass(frozen=True)
class Take:
    team_code: str
    text: str


@lru_cache
def _all() -> dict[int, tuple[Take, ...]]:
    raw = json.loads(TAKES_PATH.read_text())
    return {
        int(game_id): tuple(Take(t["team"], t["text"]) for t in takes)
        for game_id, takes in raw.items()
        if not game_id.startswith("_")
    }


def takes_for(game_id: int) -> tuple[Take, ...]:
    return _all().get(game_id, ())
