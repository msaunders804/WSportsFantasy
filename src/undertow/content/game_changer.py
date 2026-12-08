"""Game-changers: for an upcoming game, the one thing most likely to swing it for the team with
the lower win chance, and the one thing that would seal it for the team with the higher one.

Templated from the same six team measures as the team pages (`team_profile.measures_for`), so
nothing here is generated or guessed. Each sentence pairs something one team does with the
matching thing the other team allows: shots against shots allowed, finishing against
goaltending, power play against discipline, and the three mirror images.

A sentence only calls something a strength when the numbers say so: the team is in the league's
top third for it (`Measure.standing == "good"`, which a zero or a league-wide tie never is). An
attacking strength is not the story against an opponent in the top third at stopping it. When a
team has no such strength, its sentence is instead about the opponent's biggest strength and
what the team has to do about it, in neutral words. If there is nothing honest to say for a
team, it gets no sentence; if that is true of both, the game gets none.

No game-changers at all until `MIN_TEAMS` teams have played, because league places mean nothing
among two or three teams, and none for a team with no games this season.
"""

from dataclasses import dataclass

from undertow.content.team_profile import Measure

MIN_TEAMS = 6  # teams with a game played before "top third of the league" means anything

# (my measure, their measure)
PAIRS = (
    ("shots_for", "shots_against"),
    ("shooting", "saves"),
    ("power_play", "discipline"),
    ("saves", "shooting"),
    ("shots_against", "shots_for"),
    ("discipline", "power_play"),
)
MIRROR = {mine: theirs for mine, theirs in PAIRS}
ATTACK = {"shots_for", "shooting", "power_play"}

# {me} / {them}: short team names. {mine} / {theirs}: the two numbers, already formatted.
# {verb}: "swing it" or "seal it", or "win it" when the chances are level.
# Used only when {me} are in the league's top third for the measure.
_SWING = {
    "shots_for": "{me} can {verb} by flooding the net. They put up {mine} shots a game, "
    "and {them} allow {theirs}.",
    "shooting": "{me} need their finishers to stay hot. {mine} of their shots have gone in, "
    "and {them} have stopped {theirs}.",
    "power_play": "{me} can {verb} on the power play. {them} take {theirs} penalty minutes "
    "a game, and {me} score {mine} a game with the extra skater.",
    "saves": "{me} need a big night in goal. Their goalies have stopped {mine} of shots, "
    "and {them} score on {theirs} of theirs.",
    "shots_against": "{me} can {verb} by keeping it tight. They allow only {mine} shots a "
    "game, and {them} average {theirs}.",
    "discipline": "{me} have to stay out of the penalty box. They take {mine} penalty minutes "
    "a game, and {them} score {theirs} a game on the power play.",
}
_SEAL = {
    "shots_for": "{me} {verb} by owning the puck. They average {mine} shots a game against "
    "a team that allows {theirs}.",
    "shooting": "{me} {verb} if the finishing holds. {mine} of their shots have gone in, "
    "and {them} have stopped {theirs}.",
    "power_play": "{me} {verb} by making penalties hurt. They score {mine} a game on the "
    "power play, and {them} take {theirs} penalty minutes a game.",
    "saves": "{me} {verb} with steady goaltending. Their goalies have stopped {mine} of "
    "shots, and {them} score on {theirs} of theirs.",
    "shots_against": "{me} {verb} by giving nothing away. They allow only {mine} shots a "
    "game, and {them} average {theirs}.",
    "discipline": "{me} {verb} by staying out of the box. They take just {mine} penalty "
    "minutes a game, which keeps the {them} power play ({theirs} goals a game) off the ice.",
}
# Used when {me} have no strength to lean on: the story is {them}'s strength and what {me} have
# to do about it. Keyed by my measure; no claim that {me} are good at it. {open} is
# "{me} can swing it if they" or "{me} seal it if they".
_NEED = {
    "shots_against": "{open} hold down the shots. {them} average {theirs} a game, "
    "and {me} allow {mine}.",
    "saves": "{open} get the saves. {them} score on {theirs} of their shots, "
    "and {me} have stopped {mine} of the shots they have faced.",
    "discipline": "{open} stay out of the penalty box. {them} score {theirs} a game on the "
    "power play, and {me} take {mine} penalty minutes a game.",
    "shooting": "{open} solve the goalie. {them} have stopped {theirs} of shots, "
    "and {me} score on {mine} of their own.",
    "shots_for": "{open} get pucks through. {them} allow only {theirs} shots a game, "
    "and {me} average {mine}.",
}


@dataclass(frozen=True)
class GameChangers:
    swing_team: str  # the team with the lower win chance
    swing: str | None
    seal_team: str
    seal: str | None
    level: bool = False  # the page shows the chances as even, so neither team is "the leader"


def best_pair(
    mine: dict[str, Measure], theirs: dict[str, Measure], skip: str | None = None
) -> str | None:
    """The key of my strength that matters most against this opponent, or None if I have none.

    Only measures I am in the league's top third for count. My own league place counts double.
    Then, for an attacking measure, it helps if the opponent is weak at stopping it (and it is
    not the story at all if they are in the top third at stopping it); for a defensive one, the
    battle matters more when the opponent is strong at the thing I have to stop. Discipline is
    only the story against a power play in the league's top third.
    """
    best, best_score = None, None
    for my_key, their_key in PAIRS:
        if my_key == skip or my_key not in mine or their_key not in theirs:
            continue
        me, them = mine[my_key], theirs[their_key]
        if me.standing != "good":
            continue
        if my_key in ATTACK and them.standing == "good":
            continue  # do not promise goals against the league's best at preventing them
        if my_key == "discipline" and them.standing != "good":
            continue  # staying out of the box only matters against a dangerous power play
        matchup = them.place if my_key in ATTACK else them.of + 1 - them.place
        score = 2 * (me.of + 1 - me.place) + matchup
        if best_score is None or score > best_score:
            best, best_score = my_key, score
    return best


def biggest_threat(
    mine: dict[str, Measure], theirs: dict[str, Measure], skip: str | None = None
) -> str | None:
    """The key of my measure that answers the opponent's best top-third strength, or None if
    they have none. Says nothing about how good I am at it."""
    best, best_place = None, None
    for my_key, their_key in PAIRS:
        if my_key == skip or my_key not in _NEED or my_key not in mine or their_key not in theirs:
            continue
        them = theirs[their_key]
        if them.standing == "good" and (best_place is None or them.place < best_place):
            best, best_place = my_key, them.place
    return best


def _fill(template: str, key: str, me: str, them: str, mine: dict, theirs: dict, **words) -> str:
    return template.format(
        me=me, them=them, mine=mine[key].value, theirs=theirs[MIRROR[key]].value, **words
    )


def game_changers(
    favourite: str,
    favourite_measures: tuple[Measure, ...],
    underdog: str,
    underdog_measures: tuple[Measure, ...],
    level: bool = False,
) -> GameChangers | None:
    """None unless both teams have played this season, enough of the league has played for
    league places to mean something, and there is something true to say about at least one
    team. `level`: the chances round to the same number, so both sentences say "win it"."""
    fav = {m.key: m for m in favourite_measures}
    dog = {m.key: m for m in underdog_measures}
    if not fav or not dog or min(m.of for m in (*fav.values(), *dog.values())) < MIN_TEAMS:
        return None
    swing_verb, seal_verb = ("win it", "win it") if level else ("swing it", "seal it")

    # A strength each, never the same matchup told from both sides: if the underdog's swing is
    # "shots against their shots allowed", the favourite's seal is not the mirror image of it.
    swing_key = best_pair(dog, fav)
    seal_key = best_pair(fav, dog, skip=MIRROR.get(swing_key))
    swing = seal = None
    if swing_key:
        swing = _fill(_SWING[swing_key], swing_key, underdog, favourite, dog, fav, verb=swing_verb)
    if seal_key:
        seal = _fill(_SEAL[seal_key], seal_key, favourite, underdog, fav, dog, verb=seal_verb)
    # No strength to lean on: what the team has to do about the opponent's.
    if swing is None:
        swing_key = biggest_threat(dog, fav, skip=MIRROR.get(seal_key))
        if swing_key:
            opener = f"{underdog} can {swing_verb} if they"
            swing = _fill(_NEED[swing_key], swing_key, underdog, favourite, dog, fav, open=opener)
    if seal is None:
        seal_key = biggest_threat(fav, dog, skip=MIRROR.get(swing_key))
        if seal_key:
            opener = f"{favourite} {seal_verb} if they"
            seal = _fill(_NEED[seal_key], seal_key, favourite, underdog, fav, dog, open=opener)
    if swing is None and seal is None:
        return None
    return GameChangers(
        swing_team=underdog, swing=swing, seal_team=favourite, seal=seal, level=level
    )
