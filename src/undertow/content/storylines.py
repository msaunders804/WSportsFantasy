"""Storyline detectors: what stood out in a game, as short sentences built from numbers. Pure.

Each detector is a rule with thresholds (all in `review_config`) that returns zero or more
`Storyline`s: a sentence filled in from a small set of phrasings, the numbers behind it, a
plain-words explanation of any hockey term it uses, and a priority. Nothing here is written
freely, so a page cannot say something the stored data does not show. Every storyline is about
something that went right for one team; the page leads with the top three and always includes
at least one for each team.

There is deliberately no upset or odds-swing detector: no prediction was saved before these
games were played, so there is nothing honest to compare the result with.
"""

from collections.abc import Callable
from dataclasses import dataclass

from undertow.content import records
from undertow.content.game_facts import GameFacts, Goal, Goalie, Skater, clock
from undertow.content.review_checks import Checks
from undertow.content.review_config import CONFIG, ReviewConfig

TIPS = {
    "shots": "A shot on goal is a shot that would have gone in if the goalie had not stopped "
    "it. Shots that miss the net or get blocked do not count.",
    "save_pct": "Save percentage is the share of shots a goalie stopped. A mark of .941 means "
    "the goalie stopped about 94 of every 100.",
    "shutout": "A shutout means a goalie played the whole game and did not allow a goal.",
    "power_play": "A power play is when one team has an extra skater on the ice because the "
    "other team took a penalty. It usually lasts two minutes.",
    "penalty_kill": "Killing a penalty means not allowing a goal while playing a skater short.",
    "overtime": "When the score is tied after three periods, the teams play overtime. The "
    "first goal wins the game.",
    "shootout": "If nobody scores in overtime, the teams take turns sending one skater in "
    "alone against the goalie. The winner gets one extra goal added to the final score.",
    "game_winner": "The game-winning goal is the one that put the winner ahead for good: the "
    "goal that is one more than the other team finished with.",
    "hat_trick": "A hat trick is three goals by one player in one game.",
    "first": "Based on every PWHL regular-season game in our records, back to the league's "
    "first season. Playoff and preseason games are not counted.",
    "points": "A player gets one point for a goal and one point for an assist (a pass that "
    "set up a goal).",
    "faceoff": "A faceoff is how play restarts: the puck is dropped between two players and "
    "each tries to win it for her team. This is the share of faceoffs each team won.",
    "hits": "A hit is a legal body check that separates an opponent from the puck.",
    "blocks": "A blocked shot is when a skater gets in the way of a shot before it reaches "
    "the goalie.",
    "stars": "The three stars are the game's standout players, picked at the arena after "
    "the final horn.",
    "standouts": "Our own pick of each team's top skaters, from a simple score: goals count "
    "most, then assists, then shots on goal and blocked shots, then hits. Goalies have their "
    "own table.",
    "flow": "Each line climbs one step every time that team gets a shot on goal. A steep "
    "stretch means a team was getting a lot of shots. Dots are goals.",
    "momentum": "Who was pressing, minute by minute. For each minute we count every shot "
    "attempt, on goal or blocked, from two minutes before it to two minutes after it, and "
    "show which team had more. It shows where the pressure was, not who had the puck: the "
    "league's public data does not time possession, and shots that missed the net are not "
    "recorded. A team that is behind usually shoots more, so pressure and the score can "
    "disagree.",
    "territory": "Where the game was played. We take everything in the game that has a spot "
    "on the ice (every shot attempt, faceoff and hit) and count how much of it happened in "
    "each team's end and how much in the middle. It is a stand-in for time spent in each "
    "end: the league's public data does not time that, so this counts events, not minutes.",
    "decision": "Each game has one winning goalie and one losing goalie. A loss in overtime "
    "or a shootout is listed separately because the team still earns a point in the "
    "standings.",
}


@dataclass(frozen=True)
class Storyline:
    key: str  # which detector fired
    team_id: int  # the team this is a bright spot for
    priority: int
    sentence: str
    numbers: tuple[tuple[str, str], ...] = ()  # (label, value) pairs behind the sentence
    tip: str = ""  # plain-words explanation of the term used, if any
    subject: int | None = None  # player id, so one player does not fill two slots


def _pick(facts: GameFacts, key: str, phrasings: tuple[str, ...]) -> str:
    """One phrasing per detector per game, always the same one for the same game."""
    return phrasings[(facts.game_id + sum(map(ord, key))) % len(phrasings)]


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def _line(s: Skater) -> str:
    """A skater's night in plain words: "2 goals and 1 assist"."""
    parts = []
    if s.goals:
        parts.append(_count(s.goals, "goal"))
    if s.assists:
        parts.append(_count(s.assists, "assist"))
    return " and ".join(parts)


def _final(facts: GameFacts) -> str:
    return f"{facts.score_of(facts.winner.id)}-{facts.score_of(facts.loser.id)}"


def _main_goalie(goalies: list[Goalie]) -> Goalie | None:
    return max(goalies, key=lambda g: g.toi_seconds, default=None)


def _goalie_numbers(g: Goalie) -> tuple[tuple[str, str], ...]:
    return (
        ("Saves", f"{g.saves} of {g.shots_against}"),
        ("Save percentage", g.save_pct_text),
    )


def goalie_stories(facts: GameFacts, checks: Checks, config: ReviewConfig) -> list[Storyline]:
    if not checks.ok("goalies", "shots"):
        return []
    out: list[Storyline] = []
    prio = config.priorities
    for team in (facts.away, facts.home):
        goalies = facts.team_goalies(team.id)
        g = _main_goalie(goalies)
        if g is None or len(goalies) != 1 or g.save_pct is None:
            continue  # shared nets are left to the goalie table
        opponent = facts.opponent(team.id)
        own, against = facts.team_shots(team.id), facts.team_shots(opponent.id)
        won = team.id == facts.winner.id
        values = {
            "goalie": g.name,
            "saves": g.saves,
            "shots": g.shots_against,
            "team": team.short,
            "opp": opponent.short,
            "own": own,
            "against": against,
        }
        if (
            won
            and g.save_pct >= config.steal_min_save_pct
            and against - own >= config.steal_min_shot_gap
            and not g.shutout
        ):
            sentence = _pick(
                facts,
                "goalie_steal",
                (
                    "{goalie} stopped {saves} of {shots} shots, and {team} won while being "
                    "outshot {against}-{own}.",
                    "{team} was outshot {against}-{own} and still won. {goalie} made {saves} "
                    "saves on {shots} shots.",
                ),
            ).format(**values)
            numbers = (
                *_goalie_numbers(g),
                ("Shots on goal", f"{opponent.code} {against}, {team.code} {own}"),
            )
            out.append(
                Storyline(
                    "goalie_steal",
                    team.id,
                    prio["goalie_steal"],
                    sentence,
                    numbers,
                    TIPS["save_pct"],
                    g.player_id,
                )
            )
        elif g.shutout:
            sentence = _pick(
                facts,
                "shutout",
                (
                    "{goalie} stopped all {saves} shots for a shutout.",
                    "A shutout for {goalie}: {shots} shots, {saves} saves.",
                ),
            ).format(**values)
            out.append(
                Storyline(
                    "shutout",
                    team.id,
                    prio["shutout"],
                    sentence,
                    _goalie_numbers(g),
                    TIPS["shutout"],
                    g.player_id,
                )
            )
        elif (
            g.save_pct >= config.goalie_min_save_pct and g.shots_against >= config.goalie_min_shots
        ):
            sentence = _pick(
                facts,
                "goalie_night",
                (
                    "{goalie} stopped {saves} of {shots} shots for {team}.",
                    "{goalie} made {saves} saves on {shots} shots in the {team} net.",
                ),
            ).format(**values)
            # In a loss this is the bright spot, so it edges ahead of a routine winner's line.
            priority = prio["goalie_night"] + (0 if won else 2)
            out.append(
                Storyline(
                    "goalie_night",
                    team.id,
                    priority,
                    sentence,
                    _goalie_numbers(g),
                    TIPS["save_pct"],
                    g.player_id,
                )
            )
    return out


def lead_stories(facts: GameFacts, checks: Checks, config: ReviewConfig) -> list[Storyline]:
    """A comeback for the winner, and the lead the other team built along the way."""
    if facts.summary is None or not checks.ok("scoring", "box"):
        return []
    winner, loser = facts.winner, facts.loser
    best: tuple[int, Goal] | None = None  # the loser's biggest lead and the goal that made it
    for goal in facts.summary.goals:
        own = goal.home_score if loser.id == facts.home.id else goal.away_score
        other = goal.away_score if loser.id == facts.home.id else goal.home_score
        if own - other >= config.comeback_min_deficit and (best is None or own - other > best[0]):
            best = (own - other, goal)
    if best is None:
        return []
    goal = best[1]
    own = goal.home_score if loser.id == facts.home.id else goal.away_score
    other = goal.away_score if loser.id == facts.home.id else goal.home_score
    values = {
        "winner": winner.short,
        "loser": loser.short,
        "lead": f"{own}-{other}",
        "final": _final(facts),
        "how": {"OT": " in overtime", "SO": " in a shootout"}.get(facts.result_type, ""),
        "time": goal.time,
        "period": goal.period_label,
    }
    numbers = (
        ("Biggest deficit", f"{own}-{other}"),
        (
            "Final",
            f"{winner.code} {facts.score_of(winner.id)}, {loser.code} {facts.score_of(loser.id)}",
        ),
    )
    comeback = _pick(
        facts,
        "comeback",
        (
            "{winner} trailed {lead} and came back to win {final}{how}.",
            "{winner} fell behind {lead}, then came back to win {final}{how}.",
        ),
    ).format(**values)
    built = _pick(
        facts,
        "built_lead",
        (
            "{loser} led {lead} by the {time} mark of the {period} period.",
            "{loser} built a {lead} lead {time} into the {period} period.",
        ),
    ).format(**values)
    prio = config.priorities
    return [
        Storyline("comeback", winner.id, prio["comeback"], comeback, numbers),
        Storyline(
            "built_lead",
            loser.id,
            prio["built_lead"],
            built,
            (("Lead", f"{own}-{other}"), ("When", f"{goal.period_label} period, {goal.time}")),
        ),
    ]


def _elapsed(seconds: int) -> str:
    return _count(seconds, "second") if seconds < 60 else clock(seconds)


def winner_stories(facts: GameFacts, checks: Checks, config: ReviewConfig) -> list[Storyline]:
    """An overtime winner, a late go-ahead goal, or a shootout win."""
    if facts.summary is None or not checks.ok("scoring", "box"):
        return []
    prio = config.priorities
    winner = facts.winner
    if facts.result_type == "SO":
        level = facts.goals_in_play(winner.id)
        sentence = (
            f"{winner.short} won in a shootout after the teams finished overtime "
            f"tied {level}-{level}."
        )
        decider = facts.summary.shootout.decider if facts.summary.shootout else None
        if decider:
            sentence += f" {decider} scored the deciding goal."
        numbers = tuple(
            (f"{facts.team(team_id).code} shootout", f"{made} of {tried}")
            for team_id, (made, tried) in sorted(
                (facts.summary.shootout.attempts if facts.summary.shootout else {}).items()
            )
        )
        return [
            Storyline(
                "shootout_win", winner.id, prio["shootout_win"], sentence, numbers, TIPS["shootout"]
            )
        ]
    goal = next((g for g in facts.summary.goals if g.game_winner), None)
    if goal is None or goal.team_id != winner.id:
        return []
    # Only a goal that broke a tie counts: a winner that made it 3-1 was not a late escape.
    before_own = (goal.home_score if winner.id == facts.home.id else goal.away_score) - 1
    before_other = goal.away_score if winner.id == facts.home.id else goal.home_score
    if before_own != before_other:
        return []
    values = {"scorer": goal.scorer, "team": winner.short, "elapsed": _elapsed(goal.seconds)}
    if goal.period >= 4:
        sentence = _pick(
            facts,
            "overtime_winner",
            (
                "{scorer} won it for {team} {elapsed} into overtime.",
                "{scorer} scored the overtime winner for {team}, {elapsed} into the extra period.",
            ),
        ).format(**values)
        numbers = (("Winning goal", f"{goal.period_label} {goal.time}"), ("Final", _final(facts)))
        return [
            Storyline(
                "overtime_winner",
                winner.id,
                prio["overtime_winner"],
                sentence,
                numbers,
                TIPS["overtime"],
                goal.scorer_id,
            )
        ]
    left = 20 * 60 - goal.seconds
    if goal.period == 3 and left <= config.late_goal_seconds:
        values["left"] = _elapsed(left)
        sentence = _pick(
            facts,
            "late_winner",
            (
                "{scorer} scored the go-ahead goal for {team} with {left} left in the 3rd period.",
                "With {left} left in the 3rd period, {scorer} broke the tie for {team}.",
            ),
        ).format(**values)
        numbers = (("Winning goal", f"3rd {goal.time}"), ("Final", _final(facts)))
        return [
            Storyline(
                "late_winner",
                winner.id,
                prio["late_winner"],
                sentence,
                numbers,
                TIPS["game_winner"],
                goal.scorer_id,
            )
        ]
    if goal.period == 3:
        values["left"] = clock(left)
        sentence = _pick(
            facts,
            "third_period_winner",
            (
                "{scorer} scored the game-winning goal for {team} with {left} left in the "
                "3rd period.",
                "{scorer} broke the tie for {team} with {left} left in the 3rd period, and "
                "it stood as the winner.",
            ),
        ).format(**values)
        numbers = (("Winning goal", f"3rd {goal.time}"), ("Final", _final(facts)))
        return [
            Storyline(
                "third_period_winner",
                winner.id,
                prio["third_period_winner"],
                sentence,
                numbers,
                TIPS["game_winner"],
                goal.scorer_id,
            )
        ]
    return []


def record_stories(facts: GameFacts, checks: Checks, config: ReviewConfig) -> list[Storyline]:
    """League records broken or tied in this game (`content/records.py`). One storyline per
    player, and one per team that carries every team record from the night, so a rout that
    breaks three records at once still reads as one story."""
    out: list[Storyline] = []
    prio = config.priorities

    def story(event: records.RecordEvent, extra: str = "") -> Storyline:
        m = event.mark
        key = "league_record" if event.broke else "league_record_tied"
        numbers = [("New record" if event.broke else "Record", str(m.value))]
        if event.broke and event.old_value is not None:
            numbers.append(("Old record", str(event.old_value)))
        sentence = " ".join(x for x in (records.sentence(event), extra) if x)
        return Storyline(
            key, m.team_id, prio[key], sentence, tuple(numbers), records.TIP, m.player_id
        )

    by_player: dict[int, list[records.RecordEvent]] = {}
    by_team: dict[int, list[records.RecordEvent]] = {}
    for event in facts.records:
        if event.mark.player_id is not None:
            by_player.setdefault(event.mark.player_id, []).append(event)
        else:
            by_team.setdefault(event.mark.team_id, []).append(event)
    for events in by_player.values():
        # A player's best claim: a broken record before a tied one, then the book's own order.
        out.append(story(min(events, key=lambda e: (not e.broke, records.ORDER[e.mark.key]))))
    for events in by_team.values():
        events.sort(key=lambda e: (not e.broke, records.ORDER[e.mark.key]))
        lead, rest = events[0], [e for e in events[1:] if e.broke]
        out.append(story(lead, records.also(rest) if lead.broke else ""))
    return out


def franchise_stories(facts: GameFacts, checks: Checks, config: ReviewConfig) -> list[Storyline]:
    """A team's first regular-season game, goal and win. Only with the full history loaded."""
    history = facts.history
    if not history.complete:
        return []
    out: list[Storyline] = []
    prio = config.priorities
    goals_ok = facts.summary is not None and checks.ok("scoring", "box")
    for team in (facts.away, facts.home):
        if history.team_games.get(team.id, 0) != 0:
            continue
        first_goal = (
            next((g for g in facts.summary.goals if g.team_id == team.id), None)
            if goals_ok
            else None
        )
        won = team.id == facts.winner.id
        subject = first_goal.scorer_id if first_goal else None
        if first_goal and won:
            sentence = (
                f"{team.short} won its first regular-season game, and {first_goal.scorer} "
                f"scored the first goal in {team.name} history."
            )
        elif first_goal:
            sentence = _pick(
                facts,
                "franchise_first",
                (
                    "{scorer} scored the first regular-season goal in {name} history.",
                    "The first regular-season goal in {name} history belongs to {scorer}.",
                ),
            ).format(scorer=first_goal.scorer, name=team.name)
        elif won:
            sentence = f"This was the first regular-season win in {team.name} history."
        else:
            sentence = f"This was the first regular-season game in {team.name} history."
            out.append(
                Storyline("first_game", team.id, prio["first_game"], sentence, (), TIPS["first"])
            )
            continue
        numbers = ()
        if first_goal:
            numbers = (("First goal", f"{first_goal.period_label} period, {first_goal.time}"),)
        out.append(
            Storyline(
                "franchise_first",
                team.id,
                prio["franchise_first"],
                sentence,
                numbers,
                TIPS["first"],
                subject,
            )
        )
    return out


def _goal_words(s: Skater) -> str:
    if s.goals and s.assists:
        return _line(s)
    return _count(s.goals, "goal") if s.goals else _count(s.assists, "assist")


def debut_stories(facts: GameFacts, checks: Checks, config: ReviewConfig) -> list[Storyline]:
    """First regular-season games and first goals. Claimed only when the database holds every
    earlier regular-season game and shows none for her."""
    history = facts.history
    if not history.complete or not checks.ok("box"):
        return []
    out: list[Storyline] = []
    prio = config.priorities
    for team in (facts.away, facts.home):
        new = [
            s
            for s in facts.team_skaters(team.id)
            if history.skater_games.get(s.player_id, 0) == 0 and s.points > 0
        ]
        # One debut line per team: the biggest night. The rest are still in the box score.
        new.sort(key=lambda s: (-s.goals, -s.points, -s.gwg, s.name))
        for s in new[:1]:
            tail = ", including the game-winner" if s.gwg and s.goals > 1 else ""
            if s.gwg and s.goals == 1:
                tail = (
                    ": the game-winning goal"
                    if not s.assists
                    else ", and the goal was the game-winner"
                )
            sentence = f"{s.name}'s first PWHL regular-season game: {_goal_words(s)}{tail}."
            priority = (
                prio["debut"]
                + min(s.goals, 3) * config.debut_goal_bonus
                + min(s.assists, 2) * config.debut_assist_bonus
                + (config.debut_winner_bonus if s.gwg else 0)
            )
            out.append(
                Storyline(
                    "debut",
                    team.id,
                    priority,
                    sentence,
                    (
                        ("Goals", str(s.goals)),
                        ("Assists", str(s.assists)),
                        ("Shots on goal", str(s.shots)),
                    ),
                    TIPS["first"],
                    s.player_id,
                )
            )
        for s in facts.team_skaters(team.id):
            if (
                s.goals
                and history.skater_games.get(s.player_id, 0) > 0
                and history.skater_goals.get(s.player_id, 0) == 0
            ):
                games = history.skater_games[s.player_id] + 1
                sentence = f"{s.name}'s first PWHL regular-season goal came in game number {games}."
                out.append(
                    Storyline(
                        "first_goal",
                        team.id,
                        prio["first_goal"],
                        sentence,
                        (("Regular-season games", str(games)),),
                        TIPS["first"],
                        s.player_id,
                    )
                )
        if not checks.ok("goalies"):
            continue
        for g in facts.team_goalies(team.id):
            if history.goalie_games.get(g.player_id, 0) == 0 and g.started and g.shots_against:
                line = f"{_count(g.saves, 'save')} on {_count(g.shots_against, 'shot')}"
                sentence = f"{g.name}'s first PWHL regular-season game: {line}."
                out.append(
                    Storyline(
                        "goalie_debut",
                        team.id,
                        prio["goalie_debut"],
                        sentence,
                        _goalie_numbers(g),
                        TIPS["first"],
                        g.player_id,
                    )
                )
    return out


def scorer_stories(facts: GameFacts, checks: Checks, config: ReviewConfig) -> list[Storyline]:
    if not checks.ok("box"):
        return []
    out: list[Storyline] = []
    prio = config.priorities
    for s in facts.skaters:
        team = facts.team(s.team_id).short
        winner = ", including the game-winner" if s.gwg else ""
        if s.goals >= config.hat_trick_goals:
            key, tip = "hat_trick", TIPS["hat_trick"]
            sentence = f"{s.name} scored a hat trick for {team}: {_count(s.goals, 'goal')}{winner}."
        elif s.points >= config.big_night_points:
            key, tip = "big_night", TIPS["points"]
            sentence = f"{s.name} had {_line(s)} for {team}."
        elif s.goals >= config.two_goal_goals:
            key, tip = "two_goals", TIPS["game_winner"] if s.gwg else ""
            sentence = f"{s.name} scored twice for {team}{winner}."
        elif s.points >= config.two_point_points:
            key, tip = "two_points", TIPS["points"]
            line = _line(s).replace("1 goal", "a goal").replace("1 assist", "an assist")
            sentence = f"{s.name} had {line} for {team}."
        else:
            continue
        numbers = (
            ("Goals", str(s.goals)),
            ("Assists", str(s.assists)),
            ("Shots on goal", str(s.shots)),
        )
        out.append(Storyline(key, s.team_id, prio[key], sentence, numbers, tip, s.player_id))
    return out


def shot_stories(facts: GameFacts, checks: Checks, config: ReviewConfig) -> list[Storyline]:
    if not checks.ok("shots", "box"):
        return []
    away, home = facts.team_shots(facts.away.id), facts.team_shots(facts.home.id)
    if abs(away - home) < config.shot_edge_min_gap:
        return []
    team = facts.away if away > home else facts.home
    opponent = facts.opponent(team.id)
    own, other = max(away, home), min(away, home)
    lost = team.id == facts.loser.id
    sentence = _pick(
        facts,
        "shot_edge",
        (
            "{team} outshot {opp} {own}-{other}.",
            "{team} put {own} shots on goal and held {opp} to {other}.",
        ),
    ).format(team=team.short, opp=opponent.short, own=own, other=other)
    key = "shot_edge_in_loss" if lost else "shot_edge"
    numbers = (("Shots on goal", f"{team.code} {own}, {opponent.code} {other}"),)
    return [
        Storyline("shot_edge", team.id, config.priorities[key], sentence, numbers, TIPS["shots"])
    ]


def special_teams_stories(
    facts: GameFacts, checks: Checks, config: ReviewConfig
) -> list[Storyline]:
    if facts.summary is None or not checks.ok("scoring", "box"):
        return []
    out: list[Storyline] = []
    prio = config.priorities
    power = facts.summary.power_plays
    winner, loser = facts.winner, facts.loser

    def pp_numbers() -> tuple[tuple[str, str], ...]:
        return tuple(
            (f"{t.code} power play", f"{power[t.id][0]} for {power[t.id][1]}")
            for t in (facts.away, facts.home)
            if t.id in power
        )

    listed = {
        t.id: sum(1 for g in facts.summary.goals if g.team_id == t.id and g.power_play)
        for t in (winner, loser)
    }
    # The team totals and the goal list must tell the same power-play story.
    agree = all(
        t.id in power and power[t.id][0] == listed[t.id] and power[t.id][1] >= power[t.id][0]
        for t in (winner, loser)
    )
    winning_goal = next(
        (g for g in facts.summary.goals if g.game_winner and g.team_id == winner.id), None
    )
    if facts.result_type != "SO" and winning_goal is not None and winning_goal.power_play:
        sentence = _pick(
            facts,
            "special_teams",
            (
                "{team}'s winning goal came on the power play, scored by {scorer}.",
                "{scorer} scored the winning goal for {team} on the power play.",
            ),
        ).format(team=winner.short, scorer=winning_goal.scorer)
        out.append(
            Storyline(
                "special_teams",
                winner.id,
                prio["special_teams"],
                sentence,
                pp_numbers() if agree else (),
                TIPS["power_play"],
                winning_goal.scorer_id,
            )
        )
    elif agree and listed[winner.id] - listed[loser.id] >= config.pp_goal_gap:
        sentence = (
            f"{winner.short} scored {listed[winner.id]} power-play goals "
            f"to {loser.short}'s {listed[loser.id]}."
        )
        out.append(
            Storyline(
                "special_teams",
                winner.id,
                prio["special_teams"],
                sentence,
                pp_numbers(),
                TIPS["power_play"],
            )
        )
    if agree:
        for team in (facts.away, facts.home):
            opponent = facts.opponent(team.id)
            goals, chances = power[opponent.id]
            if goals == 0 and chances >= config.perfect_kill_min:
                amount = "both" if chances == 2 else f"all {chances}"
                sentence = f"{team.short} killed {amount} {opponent.short} power plays."
                out.append(
                    Storyline(
                        "perfect_kill",
                        team.id,
                        prio["perfect_kill"],
                        sentence,
                        ((f"{opponent.code} power play", f"0 for {chances}"),),
                        TIPS["penalty_kill"] + " " + TIPS["power_play"],
                    )
                )
    return out


def crowd_stories(facts: GameFacts, checks: Checks, config: ReviewConfig) -> list[Storyline]:
    crowds = facts.history.season_crowds
    mine = crowds.get(facts.game_id)
    if mine is None or len(crowds) < config.big_crowd_min_games or mine < max(crowds.values()):
        return []
    if sum(1 for v in crowds.values() if v == mine) > 1:
        return []
    sentence = f"{mine:,} fans were at {facts.venue}, the biggest crowd of the season so far."
    numbers = (("Attendance", f"{mine:,}"), ("Games so far", str(len(crowds))))
    return [
        Storyline("big_crowd", facts.home.id, config.priorities["big_crowd"], sentence, numbers)
    ]


def leader_stories(facts: GameFacts, checks: Checks, config: ReviewConfig) -> list[Storyline]:
    """The fallback that guarantees every team a line: its top skater on the night."""
    if not checks.ok("box"):
        return []
    out: list[Storyline] = []
    for team in (facts.away, facts.home):
        skaters = facts.team_skaters(team.id)
        if not skaters:
            continue
        team_goals = sum(s.goals for s in skaters)
        top = max(skaters, key=lambda s: (s.goals, s.points, s.shots, s.blocks, -s.player_id))
        numbers = (
            ("Goals", str(top.goals)),
            ("Assists", str(top.assists)),
            ("Shots on goal", str(top.shots)),
        )
        if top.goals == 1 and team_goals == 1:
            how = " on the power play" if top.pp_goals else ""
            sentence = f"{top.name} scored {team.short}'s goal{how}."
        elif top.points:
            sentence = f"{top.name} led {team.short} with {_line(top)}."
        elif top.shots:
            sentence = f"{top.name} led {team.short} with {_count(top.shots, 'shot')} on goal."
        else:
            continue
        out.append(
            Storyline(
                "team_leader",
                team.id,
                config.priorities["team_leader"],
                sentence,
                numbers,
                TIPS["points"] if top.points else TIPS["shots"],
                top.player_id,
            )
        )
    return out


Detector = Callable[[GameFacts, Checks, ReviewConfig], list[Storyline]]
DETECTORS: tuple[Detector, ...] = (
    record_stories,
    franchise_stories,
    goalie_stories,
    lead_stories,
    winner_stories,
    debut_stories,
    scorer_stories,
    shot_stories,
    special_teams_stories,
    crowd_stories,
    leader_stories,
)


def detect(facts: GameFacts, checks: Checks, config: ReviewConfig = CONFIG) -> list[Storyline]:
    """Every storyline that fired, best first, with at most one per player."""
    if not checks.ok("box"):
        return []  # the player lines disagree with the score: say nothing rather than guess
    found = [s for detector in DETECTORS for s in detector(facts, checks, config)]
    found.sort(key=lambda s: (-s.priority, s.key, s.team_id, s.sentence))
    seen: set[int] = set()
    out: list[Storyline] = []
    for story in found:
        if story.subject is not None:
            if story.subject in seen:
                continue
            seen.add(story.subject)
        out.append(story)
    # The fallback line is only for a team with nothing else to show.
    covered = {s.team_id for s in out if s.key != "team_leader"}
    return [s for s in out if s.key != "team_leader" or s.team_id not in covered]


def select(
    stories: list[Storyline], team_ids: tuple[int, int], config: ReviewConfig = CONFIG
) -> tuple[list[Storyline], list[Storyline]]:
    """(the lead storylines, the rest). The lead has at least one storyline for each team when
    one exists: the weakest pick makes room for the missing team's best."""
    top = stories[: config.top_storylines]
    for team_id in team_ids:
        if any(s.team_id == team_id for s in top):
            continue
        best = next((s for s in stories if s.team_id == team_id), None)
        if best is None:
            continue
        if len(top) >= config.top_storylines:
            # Drop the weakest pick of the team that has more than one.
            for i in range(len(top) - 1, -1, -1):
                if sum(1 for s in top if s.team_id == top[i].team_id) > 1:
                    del top[i]
                    break
            else:
                continue
        top.append(best)
    top.sort(key=lambda s: -s.priority)
    rest = [s for s in stories if s not in top][: config.more_storylines]
    return top, rest
