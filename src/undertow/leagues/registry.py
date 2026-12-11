"""Which leagues exist, which the site shows, and which a worker runs.

Two settings:
- `LEAGUES`: the leagues the site shows, in header order. Default `pwhl`.
- `WORKER_LEAGUES`: the job groups one worker process runs. Default: `core` (the site-wide and
  fantasy jobs) plus every league in `LEAGUES`. To give a league its own worker service, list it
  alone there and leave it out of the main worker's list.
"""

from undertow.leagues import lovb, mlv, pwhl
from undertow.leagues.spec import LeagueSpec

CORE = "core"

_KNOWN: dict[str, LeagueSpec] = {spec.slug: spec for spec in (pwhl.SPEC, lovb.SPEC, mlv.SPEC)}


def known() -> list[LeagueSpec]:
    return list(_KNOWN.values())


def get(slug: str) -> LeagueSpec | None:
    return _KNOWN.get(slug.lower())


def _names(value: str) -> list[str]:
    seen: list[str] = []
    for name in (part.strip().lower() for part in value.split(",")):
        if name and name not in seen:
            seen.append(name)
    return seen


def enabled(settings) -> list[LeagueSpec]:
    """The leagues the site shows, in the order the setting lists them. Unknown names are
    ignored, so a typo in a setting cannot take the site down."""
    return [_KNOWN[name] for name in _names(settings.leagues) if name in _KNOWN]


def worker_groups(settings) -> list[str]:
    """The job groups this worker runs: `core` and league slugs, known names only."""
    if settings.worker_leagues.strip():
        names = _names(settings.worker_leagues)
    else:
        names = [CORE, *(spec.slug for spec in enabled(settings))]
    return [name for name in names if name == CORE or name in _KNOWN]
