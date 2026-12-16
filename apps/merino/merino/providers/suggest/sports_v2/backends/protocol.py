"""Models and types for the sports provider."""

from datetime import timedelta
from enum import StrEnum
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, BaseModel, Field, HttpUrl

from merino.exceptions import BackendError
from merino.utils.logos import LogoCategory


class GameStatus(StrEnum):
    """Game status, as SportsDataIO reports it.

    See https://sportsdata.io/help/process-guide-game-status
    """

    Scheduled = "Scheduled"
    Delayed = "Delayed"
    Postponed = "Postponed"
    InProgress = "InProgress"
    Break = "Break"
    Suspended = "Suspended"
    Final = "Final"
    FinalOvertime = "F/OT"
    FinalShootout = "F/SO"
    Canceled = "Canceled"
    Forfeit = "Forfeit"
    NotNecessary = "NotNecessary"
    # any status not listed above.
    Unknown = "Unknown"


class SportCategory(StrEnum):
    """General type of sport"""

    Baseball = "baseball"
    Basketball = "basketball"
    Hockey = "hockey"
    Soccer = "soccer"
    # American football
    Football = "football"
    Golf = "golf"
    Racing = "racing"
    # Anything that doesn't map to a more specific category
    Misc = "misc"


class LogoLookup(StrEnum):
    """Which team field a league's logos are stored under."""

    TeamKey = "team_key"
    GlobalTeamId = "global_team_id"


class FieldNames(BaseModel, frozen=True):
    """SportsDataIO field names that differ between leagues.

    The defaults are the names most leagues use.
    """

    game_id: str = Field(default="GlobalGameID", description="Game ID field.")
    home_team_id: str = Field(
        default="GlobalHomeTeamID", description="Home team ID field on a game."
    )
    away_team_id: str = Field(
        default="GlobalAwayTeamID", description="Away team ID field on a game."
    )
    team_id: str = Field(
        default="GlobalTeamID",
        description="ID field on a team. A game's home and away team IDs point to it.",
    )
    home_score: str = Field(default="HomeTeamScore", description="Home team score field.")
    away_score: str = Field(default="AwayTeamScore", description="Away team score field.")
    updated: str = Field(
        default="Updated", description="Last update field, in the league's timezone."
    )


class League(BaseModel, frozen=True):
    """Settings unique to each league, such as endpoints, field names and timezone."""

    key: str = Field(description="Unique identifier of the league, e.g. 'nba'.")
    base_url: str = Field(description="SportsDataIO base URL for the league's API.")
    teams_endpoint: str = Field(description="Path to fetch the league's teams.")
    schedules_endpoint: str = Field(description="Path to fetch the season's schedule.")
    scores_endpoint: str = Field(description="Path to fetch scores.")
    timezone: ZoneInfo = Field(description="Timezone SportsDataIO uses for the league's dates.")
    window: timedelta = Field(description="How far back and ahead of now to keep games.")
    fields: FieldNames = Field(default=FieldNames(), description="SportsDataIO field names.")
    category: SportCategory = Field(description="General type of sport.")
    logo_category: LogoCategory | None = Field(
        default=None, description="Logo category. None when the league has no logos."
    )
    logo_lookup: LogoLookup = Field(
        default=LogoLookup.TeamKey, description="Which team field logos are stored under."
    )


class Team(BaseModel):
    """A team taking part in a game."""

    id: int = Field(description="SportsDataIO team ID.")
    key: str = Field(description="Short code from SportsDataIO, e.g. 'SF'.")
    name: str = Field(description="Full name of the team, e.g. 'San Francisco 49ers'.")
    colors: list[str] = Field(description="Hex colors, primary first.")
    search_terms: list[str] = Field(
        description="Words that match searches for this team (name, city, nicknames)."
    )


class Game(BaseModel):
    """A game, as stored in the sports index."""

    id: int = Field(description="SportsDataIO game ID.")
    league: str = Field(description="Key of the league in the league registry, e.g. 'nba'.")
    kickoff: AwareDatetime = Field(description="Start time, in UTC.")
    status: GameStatus = Field(description="Game status from SportsDataIO.")
    home_team: Team = Field(description="Home team.")
    away_team: Team = Field(description="Away team.")
    home_score: int | None = Field(description="Home team's score. Null before kickoff.")
    away_score: int | None = Field(description="Away team's score. Null before kickoff.")
    updated_at: AwareDatetime = Field(description="When SportsDataIO last updated the game.")
    expires_at: AwareDatetime = Field(
        description="When the game drops out of its league's time window and can be removed."
    )


class TeamResponse(BaseModel):
    """The home or away team in a game, in the suggest response."""

    key: str = Field(description="Short code from SportsDataIO, e.g. 'SF'.")
    name: str = Field(description="Full name of the team.")
    colors: list[str] = Field(description="Hex colors, primary first.")
    score: int | None = Field(description="Team's score. Null before kickoff.")
    icon: HttpUrl | None = Field(default=None, description="Team logo URL")


class GameResponse(BaseModel):
    """One game in the suggest response."""

    sport: str = Field(description="League name, e.g. 'NHL'.")
    sport_category: SportCategory = Field(description="General type of sport.")
    query: str = Field(description="Search query used when the game is clicked.")
    date: str = Field(description="Kickoff time, as an ISO 8601 UTC timestamp.")
    home_team: TeamResponse = Field(description="Home team.")
    away_team: TeamResponse = Field(description="Away team.")
    status: str = Field(description="Game status in readable form, e.g. 'Final - Over Time'.")
    status_type: str = Field(description="Status group: 'past', 'live', 'scheduled' or 'unknown'.")
    touched: str = Field(description="When the game was last updated, as an ISO 8601 timestamp.")


class SportsResponse(BaseModel):
    """The games returned for a sports query"""

    values: list[GameResponse] = Field(description="Games to show")


class SportsBackendError(BackendError):
    """Error raised when the sports backend can't complete a request."""
