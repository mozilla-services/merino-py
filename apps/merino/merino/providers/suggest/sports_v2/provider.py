"""Suggest provider for sports.

This is a placeholder that returns no suggestions until the search and response work lands.
"""

from merino.providers.suggest.base import BaseProvider, BaseSuggestion, SuggestionRequest
from merino.providers.suggest.sports_v2.backends.protocol import League

# words too common in team names to be worth matching on, e.g. "arsenal fc", "the gunners".
FILLER_WORDS = ["the", "fc", "club", "football"]


class Provider(BaseProvider):
    """Suggestion provider for sports.

    Handles queries that contain an intent word (e.g. "oilers game") and returns
    relevant game info.
    """

    def __init__(
        self,
        name: str,
        enabled_by_default: bool,
        query_timeout_sec: float,
        leagues: list[League],
    ) -> None:
        self._name = name
        self._enabled_by_default = enabled_by_default
        self._query_timeout_sec = query_timeout_sec
        self.leagues = leagues

    async def initialize(self) -> None:
        """Start the provider. Nothing to set up yet."""

    async def query(self, srequest: SuggestionRequest) -> list[BaseSuggestion]:
        """Return no suggestions until the search and response work lands."""
        return []
