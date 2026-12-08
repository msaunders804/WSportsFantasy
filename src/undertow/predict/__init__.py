"""Game predictions: the model, the worker job that stores pregame predictions, and the read
functions the web app uses.

- `game_model.py`: pure functions, standard library only (the deployed image has no numpy).
- `prior.py`: builds the preseason team ratings from past box scores (run by hand; writes the
  committed `prior_2026_27.json`, which is all production needs at runtime).
- `inputs.py`: this season's team totals and most recent starters, read through `undertow.data`.
- `job.py`: the worker job. The only code that writes the `analytics` schema.
- `read.py`: what the web app calls. It never runs model code.
- `backtest.py`: rolling-origin backtest against simple baselines (run by hand).
"""

MODEL_NAME = "game_model"
# Bump on any change that can alter a stored probability (model code, knobs, or the prior file).
MODEL_VERSION = "1.0.0"
