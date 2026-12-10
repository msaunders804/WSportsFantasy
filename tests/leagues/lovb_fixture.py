"""A small lovb.com schedule page, in the site's own shape, built in code.

The real page is over a megabyte, so tests build one with a handful of matches: the same field
names and quirks (unplayed sets as "$undefined", a placeholder id, `game_status` left at
"scheduled" after a match, an all-star match between conferences), written as a series of
`self.__next_f.push` calls that split the data mid-string the way the site does.
"""

import json

U = "$undefined"


def item(game_id, host, guest, start, sets=None, tag="Head-to-head", label=U, venue=None):
    stats = []
    if sets is not None:
        row = {"id": "900", "golden_set_host": U, "golden_set_guest": U}
        for n in range(1, 6):
            played = sets[n - 1] if n <= len(sets) else (U, U)
            row[f"set{n}_host"], row[f"set{n}_guest"] = played
        row["won_set_host"] = sum(1 for h, g in sets if h > g)
        row["won_set_guest"] = sum(1 for h, g in sets if g > h)
        stats = [row]
    return {
        "id": game_id,
        "gameSlug": "slug",
        "host": {"name": host[0], "slug": host[1]},
        "guest": {"name": guest[0], "slug": guest[1]},
        "startDate": start,
        "game_status": "scheduled",
        "tag": tag,
        "special_event_description": label,
        "venue": venue or {"name": "Berry Center", "city": "Houston, TX"},
        "stats": stats,
        "stream_ended": bool(sets),
    }


ATX = ("Austin", "lovb-austin-volleyball")
NEB = ("Nebraska", "lovb-nebraska-volleyball")
HOU = ("Houston", "lovb-houston-volleyball")
LA = ("Los Angeles", "la-orbit")
ATL = ("Atlanta", "lovb-atlanta-volleyball")
MAD = ("Madison", "lovb-madison-volleyball")


def opening_week(first_id="first-serve", first_sets=None, second_sets=None):
    """Four matches of the 2026-27 season plus an all-star match. By default none is played."""
    return [
        item(first_id, ATX, NEB, "2026-12-17T01:00:00.000Z", first_sets, label="LOVB First Serve"),
        item("161", HOU, LA, "2026-12-19T01:00:00.000Z", second_sets, venue=U),
        item("162", ATL, MAD, "2026-12-19T00:00:00.000Z"),
        item("170", LA, ATX, "2026-12-27T03:00:00.000Z"),
        item(
            "allstar",
            ("Eastern Conference", "eastern-conference"),
            ("Western Conference", "western-conference"),
            "2027-02-14T20:00:00.000Z",
        ),
    ]


def page(items, chunk=700) -> str:
    """The items as a lovb.com page. A shorter `games` list comes first, as on the real site."""
    row = json.dumps(
        ["$", "div", None, {"teaser": {"games": items[:1]}, "schedule": {"games": items}}],
        separators=(",", ":"),
    )
    payload = f"1a:{row}\n"
    pieces = [payload[i : i + chunk] for i in range(0, len(payload), chunk)]
    scripts = "".join(
        f"<script>self.__next_f.push([1,{json.dumps(piece)}])</script>" for piece in pieces
    )
    return f"<!DOCTYPE html><html><body><div>LOVB</div>{scripts}</body></html>"
