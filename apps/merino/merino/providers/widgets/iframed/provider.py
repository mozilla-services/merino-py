"""Framed widgets provider module that contains logic and methods to return all framed widgets."""

import aiodogstatsd
import asyncio
import datetime
import logging
import time

from typing import Any

from pydantic import HttpUrl

from merino_common.utils import cron
from merino.configs import settings

from merino.providers.widgets.iframed.backends.protocol import (
    FramedWidgetResponse,
    FramedWidgetsApiResponse,
    PromotionStatus,
)
from merino.providers.widgets.iframed.backends.framed import FramedWidgetsBackend

logger = logging.getLogger(__name__)

_inject_particle = settings.widgets.providers.framed.inject_particle
_particle_url = settings.games_providers.particle.game_url


class Provider:
    """Provider for framed widgets."""

    cron_task: asyncio.Task | None
    last_fetch_at: float
    metrics_client: aiodogstatsd.Client
    widgets_response: list[FramedWidgetResponse]

    def __init__(
        self,
        # the backend is None when the provider is disabled
        backend: FramedWidgetsBackend | None,
        cron_interval_sec: float,
        metrics_client: aiodogstatsd.Client,
        name: str,
        resync_interval_sec: float,
        enabled: bool = False,
        **kwargs: Any,
    ) -> None:
        self.backend = backend
        self.cron_interval_sec = cron_interval_sec
        self.metrics_client = metrics_client
        self.name = name
        self.resync_interval_sec = resync_interval_sec
        self._enabled = enabled
        self._inject_particle = _inject_particle

        # set instance defaults
        self.cron_task = None
        self.last_fetch_at = 0
        self.widgets_response = []

    async def initialize(self) -> None:
        """Initialize cron job and await a fetch for cold starts."""
        if self._enabled:
            # just so a failure in _fetch doesn't take down the whole pod...
            try:
                # wait for data on cold starts
                await self._fetch()
            except Exception:
                logger.warning(
                    "Initial framed widgets fetch failed - cron will retry", exc_info=True
                )

            # Run a cron job that inspects GCS for the latest semver per widget.
            cron_job = cron.Job(
                name="refresh_framed_widgets",
                interval=self.cron_interval_sec,
                condition=self._should_fetch,
                task=self._fetch,
            )

            # Store the created task on the instance variable. Otherwise it will get
            # garbage collected because asyncio's runtime only holds a weak
            # reference to it.
            self.cron_task = asyncio.create_task(cron_job())

    def shutdown(self) -> None:
        """Shutdown the cron task if it's running."""
        if self.cron_task is not None:
            _ = self.cron_task.cancel()
            self.cron_task = None

    def _should_fetch(self) -> bool:
        """Check if it's time to inspect GCS for new widget releases."""
        return (time.time() - self.last_fetch_at) >= self.resync_interval_sec

    async def _fetch(self) -> None:
        """Fetch latest framed widget releases."""
        # the backend is None when the provider is disabled, in which case there's nothing to fetch.
        # this is redundant given initialize() only fetches when enabled, but makes intent clear.
        if self.backend is None:  # pragma: no cover
            return

        self.widgets_response = await self.backend.fetch()

        self.last_fetch_at = time.time()

    async def get_widgets(self, locale: str) -> FramedWidgetsApiResponse:
        """Return latest widget versions found in GCS."""
        response = FramedWidgetsApiResponse(
            date_utc=datetime.datetime.now(datetime.timezone.utc), locale=locale, widgets=[]
        )

        # if the provider is not enabled, return response with no widget data.
        if not self._enabled:
            return response

        # create a new list for each response so we don't append particle into self.widgets_response
        widgets = [*self.widgets_response]

        # hard-code particle until converted to framed widget architecture
        if self._inject_particle:
            widgets.append(
                FramedWidgetResponse(
                    id="crossword",
                    vendor="particle",
                    enabled=True,
                    url=HttpUrl(_particle_url),
                )
            )

        response.widgets = widgets

        return response

    async def promote_widgets(
        self,
    ) -> dict[str, PromotionStatus] | None:  # pragma no cover
        """Promote a widget from the quarantine state to public consumable state. Called by the cron job CLI command."""
        if self.backend is None:
            return None

        return await self.backend.promote_widgets()
