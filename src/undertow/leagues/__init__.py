"""The real leagues Undertow covers, one spec each, and the registry that lists them.

`web` and `worker` reach league-specific code through the registry. A spec may use `ingest`,
`content`, `predict` and `data`; nothing in those packages imports `leagues`.
"""

from undertow.leagues.registry import enabled, get, known, worker_groups
from undertow.leagues.spec import LeagueSpec, Section

__all__ = ["LeagueSpec", "Section", "enabled", "get", "known", "worker_groups"]
