import math

import pytest

from undertow.predict.backtest import Pred, calibration, flat, paired_bootstrap, score

HOME_REG = {"home_goals": 3, "away_goals": 1, "result_type": "REG"}
AWAY_OT = {"home_goals": 2, "away_goals": 3, "result_type": "OT"}
AWAY_REG = {"home_goals": 0, "away_goals": 2, "result_type": "REG"}


def test_a_coin_flip_scores_ln_2():
    games = [HOME_REG, AWAY_OT, AWAY_REG]
    s = score([flat(0.5)] * 3, games)
    assert s["logloss"] == pytest.approx(math.log(2), abs=1e-4)
    assert s["brier"] == pytest.approx(0.25)
    assert s["actual_ot_rate"] == pytest.approx(1 / 3, abs=1e-3)
    assert s["actual_home_win"] == pytest.approx(1 / 3, abs=1e-3)


def test_flat_baseline_probabilities_add_up():
    p = flat(0.546)
    assert p.p_home_reg + p.p_ot + p.p_away_reg == pytest.approx(1.0)
    assert p.p_home_reg + p.p_ot / 2 == pytest.approx(p.p_home_win)


def test_confident_and_right_beats_a_coin_flip_and_confident_and_wrong_loses():
    games = [HOME_REG, AWAY_REG]
    good = [Pred(0.6, 0.2, 0.2, 0.7), Pred(0.2, 0.2, 0.6, 0.3)]
    bad = [good[1], good[0]]
    assert score(good, games)["logloss"] < math.log(2) < score(bad, games)["logloss"]
    assert score(good, games)["logloss_3way"] < score(bad, games)["logloss_3way"]


def test_calibration_bins_and_bootstrap():
    games = [HOME_REG, AWAY_REG, HOME_REG, AWAY_OT]
    preds = [flat(0.62), flat(0.65), flat(0.41), flat(0.45)]
    table = {b["bin"]: b for b in calibration(preds, games)}
    assert table["60-70%"]["games"] == 2 and table["60-70%"]["actual"] == 0.5
    assert table["40-50%"]["predicted"] == pytest.approx(0.43)
    boot = paired_bootstrap([0.5, 0.6, 0.55], [0.7, 0.7, 0.7], n=200)
    assert boot["mean_diff"] < 0 and boot["share_of_resamples_model_better"] == 1.0
