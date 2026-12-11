"""Models and types for the sports provider."""

from enum import StrEnum

from pydantic import AwareDatetime, BaseModel, Field, HttpUrl

from merino.exceptions import BackendError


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


class Team(BaseModel):
    """A team taking part in a game."""

    id: int = Field(description="SportsDataIO global team ID")
    key: str = Field(description="Short code from SportsDataIO, e.g. 'SF'.")
    name: str = Field(description="Full name of the team, e.g. 'San Francisco 49ers'.")
    colors: list[str] = Field(description="Hex colors, primary first.")
    search_terms: list[str] = Field(
        description="Words that match searches for this team (name, city, nicknames)."
    )


class Game(BaseModel):
    """A game, as stored in the sports index."""

    id: int = Field(description="SportsDataIO global game ID.")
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
