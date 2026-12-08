"""Public explainer: how the game predictions are made and how well they have done.

Read-only, no login, no database. Every number on the page comes from the model's own
parameters (`predict.game_model.Params`), the committed preseason ratings file and the committed
backtest results, so the page cannot drift from what the model actually does. Always public,
even while `/predictions` itself is behind `PREDICTIONS_ENABLED` (docs/decisions.md, 2026-12-08).
"""

import json
from dataclasses import dataclass
from functools import lru_cache

from fastapi import APIRouter, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse

from undertow.config import get_settings
from undertow.data.session import session_factory
from undertow.predict import MODEL_VERSION
from undertow.predict.backtest import RESULTS_PATH
from undertow.predict.game_model import Params
from undertow.predict.prior import PRIOR_PATH
from undertow.web.games import logos_by_code

router = APIRouter()
CACHE = "public, max-age=3600"

# Plain names for the comparison methods in the backtest file, in the order shown.
BASELINES = [
    ("model", "Our model"),
    ("Elo (fair home edge, 50% carry-over)", "A win-loss rating (Elo)"),
    ("home rate (54.6%)", "Always give the home team the same edge"),
    ("prior only", "Our preseason projection, never updated"),
    ("coin flip", "A coin flip (50/50 every game)"),
]
SEASON_NAMES = {"season 1": "2024", "season 5": "2024-25", "season 8": "2025-26"}
MIN_BIN_GAMES = 20  # smaller groups are too few games to say anything about


@dataclass(frozen=True)
class ScoreRow:
    label: str
    logloss: float
    is_model: bool


@dataclass(frozen=True)
class SeasonRow:
    name: str
    games: int
    model: float
    coin_flip: float
    home_rate: float


@dataclass(frozen=True)
class BinRow:
    label: str
    games: int
    predicted_pct: int
    actual_pct: int


@dataclass(frozen=True)
class MethodsView:
    model_version: str
    games: int
    home_win_pct: int
    ot_pct: int
    shootout_share_pct: int
    k_shots: int
    k_save: int
    k_finish: int
    scores: list[ScoreRow]
    seasons: list[SeasonRow]
    bins: list[BinRow]
    small_bin_games: int
    model_right_pct: float
    home_right_pct: float
    passed_own_bar: bool
    history_seasons: int


def _pct(x: float) -> int:
    return int(x * 100 + 0.5)


@lru_cache
def methods_view() -> MethodsView:
    results = json.loads(RESULTS_PATH.read_text())
    prior = json.loads(PRIOR_PATH.read_text())
    pooled = results["scores"]["pooled"]
    params = Params()
    bins = results["calibration_pooled"]
    return MethodsView(
        model_version=MODEL_VERSION,
        games=pooled["model"]["games"],
        home_win_pct=_pct(pooled["model"]["actual_home_win"]),
        ot_pct=_pct(pooled["model"]["actual_ot_rate"]),
        shootout_share_pct=_pct(prior["league"]["so_share"]),
        k_shots=int(params.k_shots),
        k_save=int(params.k_save),
        k_finish=int(params.k_finish),
        scores=[
            ScoreRow(label, pooled[key]["logloss"], key == "model")
            for key, label in BASELINES
            if key in pooled
        ],
        seasons=[
            SeasonRow(
                name,
                results["scores"][key]["model"]["games"],
                results["scores"][key]["model"]["logloss"],
                results["scores"][key]["coin flip"]["logloss"],
                results["scores"][key]["home rate (54.6%)"]["logloss"],
            )
            for key, name in SEASON_NAMES.items()
            if key in results["scores"]
        ],
        bins=[
            BinRow(b["bin"], b["games"], _pct(b["predicted"]), _pct(b["actual"]))
            for b in bins
            if b["games"] >= MIN_BIN_GAMES
        ],
        small_bin_games=sum(b["games"] for b in bins if b["games"] < MIN_BIN_GAMES),
        model_right_pct=round(pooled["model"]["accuracy"] * 100, 1),
        home_right_pct=round(pooled["home rate (54.6%)"]["accuracy"] * 100, 1),
        passed_own_bar=bool(results["ship_rule"]["passed"]),
        history_seasons=len(prior["inputs"]["history"]),
    )


def example_logos() -> dict[str, str]:
    """Team logos for the worked example. The page must still load with no database."""
    try:
        with session_factory()() as session:
            return logos_by_code(session)
    except Exception:
        return {}


@router.get("/how-predictions-work", response_class=HTMLResponse)
async def how_predictions_work(request: Request) -> Response:
    from undertow.web.app import templates  # the app's shared Jinja environment

    logos = await run_in_threadpool(example_logos)
    response = templates.TemplateResponse(
        request,
        "how_predictions_work.html",
        {"app_name": get_settings().app_name, "m": methods_view(), "logos": logos},
    )
    response.headers["Cache-Control"] = CACHE
    return response
