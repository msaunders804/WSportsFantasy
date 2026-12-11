"""Hockey words in plain words, for the PWHL basics page.

Where a word already has a "?" explanation on the game pages (`storylines.TIPS`), the glossary
uses that same sentence, so a word never means two things on the site. Words the game pages do
not explain are written here. Each entry has an anchor, so any page can link to a word
(`/pwhl/basics#power-play`).
"""

from dataclasses import dataclass

from undertow.content.storylines import TIPS


@dataclass(frozen=True)
class Word:
    term: str
    meaning: str

    @property
    def anchor(self) -> str:
        return self.term.lower().replace(" ", "-").replace("'", "")


@dataclass(frozen=True)
class Group:
    title: str
    words: tuple[Word, ...]


HOCKEY: tuple[Group, ...] = (
    Group(
        "The game",
        (
            Word(
                "Period",
                "One of the three 20-minute parts of a game. The clock stops whenever play "
                "stops, so a period takes about 40 minutes of real time.",
            ),
            Word(
                "Regulation",
                "The three periods, before any overtime. A team that wins in regulation gets "
                "the most points in the standings.",
            ),
            Word("Overtime", TIPS["overtime"]),
            Word("Shootout", TIPS["shootout"]),
            Word("Faceoff", TIPS["faceoff"].split(" This is the share")[0]),
            Word("Carrying the play", TIPS["control"]),
            Word(
                "Line change",
                "Skaters play in short bursts of under a minute, then swap with teammates "
                "from the bench, often while play carries on.",
            ),
            Word(
                "Offside",
                "An attacking player may not cross the other team's blue line before the "
                "puck does. If she does, play stops and restarts with a faceoff outside "
                "the zone.",
            ),
            Word(
                "Icing",
                "Shooting the puck from your own half all the way past the other team's "
                "goal line without anyone touching it. Play stops and the faceoff comes "
                "back to your end. A team that is a skater short is allowed to do it.",
            ),
        ),
    ),
    Group(
        "Players",
        (
            Word(
                "Skater",
                "Any player who is not the goalie. A team has five on the ice: three "
                "forwards and two defenders.",
            ),
            Word("Forward", "A skater whose main job is to attack and score."),
            Word(
                "Defender",
                "A skater whose main job is to stop the other team's attacks. Also called "
                "a defence player.",
            ),
            Word(
                "Goalie",
                "The player who guards the net. Also called a goaltender or netminder.",
            ),
            Word("Three stars", TIPS["stars"]),
        ),
    ),
    Group(
        "Scoring",
        (
            Word("Shot on goal", TIPS["shots"]),
            Word("Assist", "A pass that set up a goal. Up to two players can get one on a goal."),
            Word("Point", TIPS["points"]),
            Word("Hat trick", TIPS["hat_trick"]),
            Word("Game-winning goal", TIPS["game_winner"]),
            Word(
                "Empty net",
                "A team that is behind late in a game often swaps its goalie for an extra "
                "skater. Its net is then empty, and a goal scored into it is an "
                "empty-net goal.",
            ),
        ),
    ),
    Group(
        "Goalies",
        (
            Word("Save", "A shot on goal that the goalie stopped."),
            Word("Save percentage", TIPS["save_pct"]),
            Word("Shutout", TIPS["shutout"]),
            Word("Goalie decision", TIPS["decision"]),
        ),
    ),
    Group(
        "Penalties",
        (
            Word(
                "Penalty",
                "When a player breaks a rule, she sits in the penalty box and her team "
                "plays a skater short. A minor penalty lasts two minutes, a major five.",
            ),
            Word("Power play", TIPS["power_play"]),
            Word("Penalty kill", TIPS["penalty_kill"]),
            Word(
                "Short-handed",
                "Playing with fewer skaters because of a penalty. A goal scored then is a "
                "short-handed goal.",
            ),
            Word(
                "Jailbreak",
                "A PWHL rule: if a team scores while short-handed, its player serving a "
                "minor penalty is let out of the box straight away.",
            ),
            Word(
                "No Escape",
                "A PWHL rule: when a team takes a penalty, the players it has on the ice "
                "must stay out for the next faceoff, so they start the penalty kill tired.",
            ),
        ),
    ),
    Group(
        "Physical play",
        (
            Word("Hit", TIPS["hits"]),
            Word("Blocked shot", TIPS["blocks"]),
            Word(
                "Body check",
                "Using the body to knock an opponent off the puck. The PWHL allows it "
                "when a player is clearly going for the puck, mostly along the boards.",
            ),
        ),
    ),
)


def words(groups: tuple[Group, ...] = HOCKEY) -> list[Word]:
    return [w for g in groups for w in g.words]
