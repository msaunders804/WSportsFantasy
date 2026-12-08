"""Game-changers: for an upcoming game, the one thing most likely to swing it for the team with
the lower win chance, and the one thing that would seal it for the team with the higher one.

Templated from the same six team measures as the team pages (`team_profile.measures_for`), so
nothing here is generated or guessed. Each sentence pairs something one team does with the
matching thing the other team allows: shots against shots allowed, finishing against
goaltending, power play against discipline, and the three mirror images. The pairing chosen is
the one that matters most: something the team itself does well (that counts double), against an
opponent who is weak at stopping it, or strong at the thing the team has to stop.

A team with no games this season has no measures; the caller then shows no game-changers rather
than a sentence about nothing.
"""

from dataclasses import dataclass

from undertow.content.team_profile import Measure

# (my measure, their measure)
PAIRS = (
    ("shots_for", "shots_against"),
    ("shooting", "saves"),
    ("power_play", "discipline"),
    ("saves", "shooting"),
    ("shots_against", "shots_for"),
    ("discipline", "power_play"),
)

# {me} / {them}: short team names. {mine} / {theirs}: the two numbers, already formatted.
_SWING = {
    "shots_for": "{me} can swing it by flooding the net. They put up {mine} shots a game, "
    "and {them} allow {theirs}.",
    "shooting": "{me} need their finishers to stay hot. {mine} of their shots have gone in, "
    "and {them} have stopped {theirs}.",
    "power_play": "{me} can swing it on the power play. {them} take {theirs} penalty minutes "
    "a game, and {me} score {mine} a game with the extra skater.",
    "saves": "{me} need a big night in goal. Their goalies have stopped {mine} of shots, "
    "and {them} score on {theirs} of theirs.",
    "shots_against": "{me} can swing it by keeping it tight. They allow only {mine} shots a "
    "game, and {them} average {theirs}.",
    "discipline": "{me} have to stay out of the penalty box. They take {mine} penalty minutes "
    "a game, and {them} score {theirs} a game on the power play.",
}
_SEAL = {
    "shots_for": "{me} seal it by owning the puck. They average {mine} shots a game against "
    "a team that allows {theirs}.",
    "shooting": "{me} seal it if the finishing holds. {mine} of their shots have gone in, "
    "and {them} have stopped {theirs}.",
    "power_play": "{me} seal it by making penalties hurt. They score {mine} a game on the "
    "power play, and {them} take {theirs} penalty minutes a game.",
    "saves": "{me} seal it with steady goaltending. Their goalies have stopped {mine} of "
    "shots, and {them} score on {theirs} of theirs.",
    "shots_against": "{me} seal it by giving nothing away. They allow only {mine} shots a "
    "game, and {them} average {theirs}.",
    "discipline": "{me} seal it by staying out of the box. They take just {mine} penalty "
    "minutes a game, which keeps {them}'s power play ({theirs} goals a game) off the ice.",
}


@dataclass(frozen=True)
class GameChangers:
    swing_team: str  # the team with the lower win chance
    swing: str
    seal_team: str
    seal: str


ATTACK = {"shots_for", "shooting", "power_play"}


def best_pair(
    mine: dict[str, Measure], theirs: dict[str, Measure], skip: str | None = None
) -> str | None:
    """The key of my measure that matters most against this opponent.

    My own league place counts double: the sentence is about something I do well. Then, for an
    attacking measure, it helps if the opponent is weak at stopping it; for a defensive one, the
    battle matters more when the opponent is strong at the thing I have to stop. A measure I am
    in the bottom third for is never the story unless nothing else is left, and discipline is only
    the story against a power play in the league's top third.
    """
    best, best_score = None, None
    for my_key, their_key in PAIRS:
        if my_key == skip or my_key not in mine or their_key not in theirs:
            continue
        me, them = mine[my_key], theirs[their_key]
        if my_key == "discipline" and them.standing != "good":
            continue  # staying out of the box only matters against a dangerous power play
        matchup = them.place if my_key in ATTACK else them.of + 1 - them.place
        score = 2 * (me.of + 1 - me.place) + matchup - (100 if me.standing == "poor" else 0)
        if best_score is None or score > best_score:
            best, best_score = my_key, score
    return best


def _fill(templates: dict, key: str, me: str, them: str, mine: dict, theirs: dict) -> str:
    their_key = dict(PAIRS)[key]
    return templates[key].format(
        me=me, them=them, mine=mine[key].value, theirs=theirs[their_key].value
    )


def game_changers(
    favourite: str,
    favourite_measures: tuple[Measure, ...],
    underdog: str,
    underdog_measures: tuple[Measure, ...],
) -> GameChangers | None:
    """None unless both teams have played this season."""
    fav = {m.key: m for m in favourite_measures}
    dog = {m.key: m for m in underdog_measures}
    swing_key = best_pair(dog, fav)
    if swing_key is None:
        return None
    # Do not tell the same story twice: if the underdog's swing is "shots against their shots
    # allowed", the favourite's seal is not the mirror image of it.
    mirror = {b: a for a, b in PAIRS}[swing_key]
    seal_key = best_pair(fav, dog, skip=mirror)
    if seal_key is None:
        return None
    return GameChangers(
        swing_team=underdog,
        swing=_fill(_SWING, swing_key, underdog, favourite, dog, fav),
        seal_team=favourite,
        seal=_fill(_SEAL, seal_key, favourite, underdog, fav, dog),
    )
