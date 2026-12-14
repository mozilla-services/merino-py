"""Every league the sports provider supports, keyed by league key."""

from merino.providers.suggest.sports_v2.backends.leagues.mlb import MLB
from merino.providers.suggest.sports_v2.backends.leagues.nba import NBA
from merino.providers.suggest.sports_v2.backends.leagues.nfl import NFL
from merino.providers.suggest.sports_v2.backends.leagues.nhl import NHL
from merino.providers.suggest.sports_v2.backends.leagues.soccer import UCL
from merino.providers.suggest.sports_v2.backends.protocol import League

LEAGUES: dict[str, League] = {league.key: league for league in (NFL, NBA, NHL, MLB, UCL)}


def resolve_leagues(keys: list[str]) -> list[League]:
    """Return the leagues for the given keys.

    Raises:
        ValueError: If a key isn't in the registry.
    """
    unknown = [key for key in keys if key not in LEAGUES]
    if unknown:
        raise ValueError(f"Unknown sports leagues in config: {', '.join(unknown)}")
    return [LEAGUES[key] for key in keys]
