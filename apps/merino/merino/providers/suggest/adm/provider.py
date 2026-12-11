"""AdM integration that provides sponsored suggestions."""

import asyncio
import logging
import time
from enum import Enum, unique
from typing import Any, Final, cast

import aiodogstatsd
from moz_merino_ext.amp import AmpIndexManager, PyAmpResult

from pydantic import HttpUrl

from merino.configs import settings
from merino.optimizers.models import EngagementMetrics, ThompsonCandidate
from merino.optimizers.thompson import ThompsonSampler
from merino.providers.suggest.adm.backends.protocol import (
    EngagementData,
    FormFactor,
)
from merino.utils.gcs.engagement.filemanager import (
    EngagementFilemanager,
)
from merino_common.utils import cron
from merino.utils.query_processing.normalization import get_pipeline
from merino.providers.suggest.adm.backends.protocol import AdmBackend, SuggestionContent
from merino.providers.suggest.adm.fuzzy import rejection_reason
from merino.providers.suggest.base import (
    BaseProvider,
    BaseSuggestion,
    SuggestionRequest,
)
from merino.providers.suggest.custom_details import AmpDetails, CustomDetails

logger = logging.getLogger(__name__)


@unique
class IABCategory(str, Enum):
    """Enum for IAB categories.

    Suggestions with the category `SHOPPING` will be labelled as
    sponsored suggestions. Otherwise, they're nonsponsored.
    """

    SHOPPING: Final = "22 - Shopping"
    EDUCATION: Final = "5 - Education"


@unique
class MatchType(str, Enum):
    """How a served AMP suggestion matched, for the `providers.adm.served` reach metric."""

    EXACT_PREFIX: Final = "exact_prefix"
    FUZZY: Final = "fuzzy"
    NORMALIZED: Final = "normalized"


# Used whenever the `icon` field is missing from the suggestion payload.
MISSING_ICON_ID: Final = "-1"
FORM_FACTORS_FALLBACK_MAPPING = {
    "other": FormFactor.DESKTOP.value,
    "tablet": FormFactor.PHONE.value,
    "desktop": FormFactor.DESKTOP.value,
    "phone": FormFactor.PHONE.value,
}

FALLBACK_FORM_FACTOR: str = "other"
FALLBACK_COUNTRY_CODE: str = "US"
TS_DRY_RUN: bool = settings.providers.adm.thompson.dry_run
# toggles AMP fuzzy matching + query normalization
AMP_FUZZY_ENABLED: bool = settings.providers.adm.fuzzy.enabled
# providers that receive normalized queries (AMP gated per-environment)
NORMALIZATION_PROVIDERS = frozenset(settings.query_normalization.providers)


class SponsoredSuggestion(BaseSuggestion):
    """Model for sponsored suggestions."""

    block_id: int
    full_keyword: str
    advertiser: str
    impression_url: HttpUrl
    click_url: HttpUrl


class NonsponsoredSuggestion(BaseSuggestion):
    """Model for nonsponsored suggestions.

    Both `impression_url` and `click_url` are optional compared to
    sponsored suggestions.
    """

    block_id: int
    full_keyword: str
    advertiser: str
    impression_url: HttpUrl | None = None
    click_url: HttpUrl | None = None


class Provider(BaseProvider):
    """Suggestion provider for adMarketplace via Remote Settings or MARS."""

    suggestion_content: SuggestionContent
    # Store the value to avoid fetching it from settings every time as that'd
    # require a three-way dict lookup.
    score: float
    last_fetch_at: float
    cron_task: asyncio.Task
    backend: AdmBackend
    resync_interval_sec: float
    min_attempted_count: int
    thompson: ThompsonSampler | None = None
    engagement_resync_interval_sec: float
    engagement_data: EngagementData
    filemanager: EngagementFilemanager
    last_engagement_fetch_at: float
    engagement_cron_task: asyncio.Task
    staleness_cron_task: asyncio.Task

    def __init__(
        self,
        backend: AdmBackend,
        metrics_client: aiodogstatsd.Client,
        score: float,
        name: str,
        resync_interval_sec: float,
        cron_interval_sec: float,
        engagement_gcs_bucket: str,
        engagement_resync_interval_sec: float,
        engagement_blob_name: str,
        enabled_by_default: bool = True,
        min_attempted_count: int = 0,
        thompson: ThompsonSampler | None = None,
        **kwargs: Any,
    ) -> None:
        """Store the given Remote Settings backend on the provider."""
        self.backend = backend
        self.metrics_client = metrics_client
        self.score = score
        self.resync_interval_sec = resync_interval_sec
        self.cron_interval_sec = cron_interval_sec
        self.suggestion_content = SuggestionContent(index_manager=AmpIndexManager(), icons={})  # type: ignore[no-untyped-call]
        self._name = name
        self._enabled_by_default = enabled_by_default
        self.min_attempted_count = min_attempted_count
        self.thompson = thompson
        self.engagement_resync_interval_sec = engagement_resync_interval_sec
        self.engagement_data = EngagementData(amp={}, amp_aggregated={})
        self.last_engagement_fetch_at = 0
        self.filemanager = EngagementFilemanager(
            gcs_bucket_path=engagement_gcs_bucket,
            blob_name=engagement_blob_name,
        )
        super().__init__(**kwargs)

    async def initialize(self) -> None:
        """Initialize cron job."""
        try:
            await self._fetch()
        except Exception as e:
            logger.warning(
                "Failed to fetch data from Remote Settings, will retry it soon",
                extra={"error message": f"{e}"},
            )
            # Set the last fetch timestamp to 0 so that the cron job will retry
            # the fetch upon the next tick.
            self.last_fetch_at = 0

        # Run a cron job that resyncs data from Remote Settings in the background.
        cron_job = cron.Job(
            name="resync_rs_data",
            interval=self.cron_interval_sec,
            condition=self._should_fetch,
            task=self._fetch,
        )
        # Store the created task on the instance variable. Otherwise it will get
        # garbage collected because asyncio's runtime only holds a weak
        # reference to it.
        self.cron_task = asyncio.create_task(cron_job())

        await self._fetch_engagement_data()
        engagement_cron_job = cron.Job(
            name="resync_engagement_data",
            interval=self.cron_interval_sec,
            condition=self._should_fetch_engagement,
            task=self._fetch_engagement_data,
        )
        self.engagement_cron_task = asyncio.create_task(engagement_cron_job())

        staleness_cron_job = cron.Job(
            name="mars_staleness_metric",
            interval=self.cron_interval_sec,
            condition=self._should_emit_staleness,
            task=self._emit_staleness,
        )
        self.staleness_cron_task = asyncio.create_task(staleness_cron_job())

    def _should_emit_staleness(self) -> bool:
        """Check if the backend tracks data staleness."""
        return getattr(self.backend, "last_new_data_at", 0) > 0

    async def _emit_staleness(self) -> None:
        """Emit the data staleness gauge for the MARS backend."""
        last_new_data_at: float = getattr(self.backend, "last_new_data_at", 0)
        if last_new_data_at > 0:
            staleness = time.time() - last_new_data_at
            self.metrics_client.gauge(
                "mars.data.staleness_seconds",
                value=staleness,
            )

    def _should_fetch(self) -> bool:
        """Check if it should fetch data from Remote Settings."""
        return (time.time() - self.last_fetch_at) >= self.resync_interval_sec

    def _should_fetch_engagement(self) -> bool:
        """Check if it should fetch engagement data from GCS."""
        return (time.time() - self.last_engagement_fetch_at) >= self.engagement_resync_interval_sec

    async def _fetch(self) -> None:
        """Fetch suggestions, keywords, and icons from Remote Settings."""
        self.suggestion_content = await self.backend.fetch()
        self.last_fetch_at = time.time()
        self._refresh_normalization_terms()

    def _refresh_normalization_terms(self) -> None:
        """Feed MARS full keywords to the normalization canonical (AMP arm only)."""
        pipeline = get_pipeline()
        if pipeline is None or self.name not in NORMALIZATION_PROVIDERS:
            return
        index_manager = self.suggestion_content.index_manager
        full_keywords: set[str] = set()
        for idx_id in index_manager.list():
            full_keywords.update(index_manager.full_keywords(idx_id))
        pipeline.update_mars_terms(full_keywords)

    async def _fetch_engagement_data(self) -> None:
        """Fetch engagement data from GCS and store it in memory.

        If the fetch returns no data, `last_engagement_fetch_at` is not updated
        so the cron job retries on the next tick.
        """
        try:
            data = await self.filemanager.get_file()
            if data is None:
                logger.warning("Engagement data fetch returned None, will retry on next tick")
                return
            self.engagement_data = EngagementData.model_validate(data.model_dump())
            self.last_engagement_fetch_at = time.time()
        except Exception as e:
            logger.warning(
                "Failed to fetch engagement data from GCS",
                extra={"error": str(e)},
            )

    def hidden(self) -> bool:  # noqa: D102
        return False

    def normalize_query(self, query: str) -> str:
        """Convert a query string to lowercase and remove leading spaces."""
        return query.lstrip().lower()

    def _fetch_engagement_metrics(self, suggestion: PyAmpResult, query: str) -> EngagementMetrics:
        """Fetch engagement metrics for an AMP suggestion."""
        advertiser = suggestion.advertiser.lower()
        engaged, attempted = 1, 1

        keyword_key = f"{advertiser}/{query}"
        if entry := self.engagement_data.amp.get(keyword_key):
            kw_metrics = entry.live or entry.historical
            if kw_metrics:
                return EngagementMetrics(
                    engaged=kw_metrics.clicks, attempted=kw_metrics.impressions
                )

        return EngagementMetrics(engaged=engaged, attempted=attempted)

    def _is_thompson_eligible(self) -> bool:
        """Return True if Thompson sampling should be applied to this request."""
        if not self.thompson:
            return False
        if not self.engagement_data.amp:
            return False
        return True

    def _select(self, suggestions: list[PyAmpResult], query: str) -> PyAmpResult | None:
        def _sampling() -> PyAmpResult | None:
            """Thompson sampling helper function."""
            candidates = [
                ThompsonCandidate(id=i, metrics=self._fetch_engagement_metrics(suggestion, query))
                for i, suggestion in enumerate(suggestions)
            ]

            tags = {}
            if suggestions:
                # FIXME(nanj): this uses the first element as the subject as `suggestions`
                # should always be a singleton list. Update it if that's false in the future.
                tags["subject"] = suggestions[0].advertiser.lower()
                tags["below_threshold"] = (
                    "true"
                    if cast(ThompsonSampler, self.thompson).below_threshold(candidates[0])
                    else "false"
                )

            # If it's the only candidate with an attempted count less than the threshold, skip sampling.
            if len(candidates) == 1 and candidates[0].metrics.attempted < self.min_attempted_count:
                self.metrics_client.increment(
                    "providers.adm.thompson.select", tags={"outcome": "skipped", **tags}
                )
                return suggestions[0]

            winner = cast(ThompsonSampler, self.thompson).sample(candidates)
            if winner:
                self.metrics_client.increment(
                    "providers.adm.thompson.select", tags={"outcome": "selected", **tags}
                )
                winner_idx: int = winner.id
                return suggestions[winner_idx]
            else:
                self.metrics_client.increment(
                    "providers.adm.thompson.select", tags={"outcome": "suppressed", **tags}
                )
                return None

        if self._is_thompson_eligible():
            winner = _sampling()
            if not TS_DRY_RUN:
                return winner

        return suggestions[0] if suggestions else None

    def _query_index(
        self, idx_id: str, query: str, fuzzy: bool, supports_redirect_ads: bool
    ) -> list[PyAmpResult]:
        """Query the AMP index; on the fuzzy arm, drop guardrail-failing fuzzy candidates.

        Exact/prefix results pass through unchanged. Fuzzy candidates (only produced on
        an exact miss when ``fuzzy`` is set) are filtered through the guardrails.

        Before that, candidates flagged ``destination_url_has_blocked_redirects`` are
        dropped unless ``supports_redirect_ads`` is set.
        """
        suggestions = self.suggestion_content.index_manager.query(idx_id, query, fuzzy=fuzzy)
        if not supports_redirect_ads:
            eligible = [
                suggestion
                for suggestion in suggestions
                if not suggestion.destination_url_has_blocked_redirects
            ]
            if filtered_count := len(suggestions) - len(eligible):
                self.metrics_client.increment(
                    "providers.adm.blocked_redirects.filtered", value=filtered_count
                )
            suggestions = eligible
        if not fuzzy or not suggestions or suggestions[0].matched_via != "fuzzy":
            return suggestions

        self.metrics_client.increment("providers.adm.fuzzy.candidate_found")
        kept: list[PyAmpResult] = []
        for suggestion in suggestions:
            reason = rejection_reason(query, suggestion.full_keyword)
            if reason is None:
                kept.append(suggestion)
            else:
                self.metrics_client.increment(
                    "providers.adm.fuzzy.rejected", tags={"reason": reason}
                )
        self.metrics_client.increment(
            "providers.adm.fuzzy.served" if kept else "providers.adm.fuzzy.miss"
        )
        return kept

    async def query(self, srequest: SuggestionRequest) -> list[BaseSuggestion]:
        """Provide suggestion for a given query."""
        q: str = srequest.query
        # AMP engagement key (lstrip+lower of raw query, matches offline key); falls back to `q`.
        engagement_query: str = srequest.adm_engagement_query or q
        form_factor = srequest.user_agent.form_factor if srequest.user_agent else None
        country = srequest.geolocation.country

        # Set the fallback country code and form factor if absent. See "DISCO-3971" for details.
        form_factor = form_factor or FALLBACK_FORM_FACTOR
        country = country or FALLBACK_COUNTRY_CODE

        segment = (FORM_FACTORS_FALLBACK_MAPPING.get(form_factor, FormFactor.DESKTOP.value),)
        idx_id = f"{country}/{segment}"
        if (
            self.suggestion_content.index_manager.has(idx_id)
            and (
                suggestions := self._query_index(
                    idx_id, q, AMP_FUZZY_ENABLED, srequest.supports_redirect_ads
                )
            )
            and (res := self._select(suggestions, engagement_query))
        ):
            is_sponsored = res.iab_category == IABCategory.SHOPPING

            # Reach split: net-new (fuzzy / normalization) vs exact-prefix baseline.
            if res.matched_via == "fuzzy":
                match_type = MatchType.FUZZY
            elif engagement_query != q:
                match_type = MatchType.NORMALIZED
            else:
                match_type = MatchType.EXACT_PREFIX
            self.metrics_client.increment(
                "providers.adm.served", tags={"match_type": match_type.value}
            )

            # A suggestion gets the "top pick" UI treatment when the query starts with
            # `top_pick_prefix` if specified by MARS.
            is_top_pick = False
            if res.top_pick_prefix is not None:
                is_top_pick = q.startswith(res.top_pick_prefix)
                if is_top_pick:
                    self.metrics_client.increment(
                        "providers.adm.top_pick_promotion",
                        tags={
                            "advertiser": res.advertiser.lower(),
                            "prefix_length": len(res.top_pick_prefix),
                        },
                    )

            url: str = res.url
            # Use the suggestion's own score, capped at 1.0, only when it's higher than
            # the default.
            score: float = (
                min(res.score, 1.0)
                if res.score is not None and res.score > self.score
                else self.score
            )

            suggestion_dict: dict[str, Any] = {
                "block_id": res.block_id,
                "full_keyword": res.full_keyword,
                "title": res.title,
                "url": url,
                "categories": res.serp_categories,
                "impression_url": res.impression_url,
                "click_url": res.click_url,
                "provider": self.name,
                "advertiser": res.advertiser,
                "is_sponsored": is_sponsored,
                "icon": self.suggestion_content.icons.get(res.icon, MISSING_ICON_ID),
                "score": score,
                "is_top_pick": is_top_pick,
                "custom_details": CustomDetails(
                    amp=AmpDetails(
                        header_text=res.header_text,
                        suggestion_id=res.suggestion_id,
                    )
                )
                if res.header_text is not None or res.suggestion_id is not None
                else None,
            }
            return [
                (
                    SponsoredSuggestion(**suggestion_dict)
                    if is_sponsored
                    else NonsponsoredSuggestion(**suggestion_dict)
                )
            ]
        return []
