"""Backend that fetches sponsored suggestion data from the MARS API."""

import asyncio
from asyncio import Task
import json
import logging
import time
from urllib.parse import urljoin

import aiodogstatsd
import httpx
from moz_merino_ext.amp import AmpIndexManager

from merino.configs import settings
from merino.exceptions import BackendError
from merino.providers.suggest.adm.backends.protocol import (
    FormFactor,
    SegmentKey,
    SuggestionContent,
)
from merino_common.utils.http_client import create_http_client
from merino.utils.icon_processor import IconProcessor
from merino.utils.task_runner import gather

logger = logging.getLogger(__name__)


class MarsError(BackendError):
    """Error during interaction with the MARS API."""


class MarsBackend:
    """Backend that connects to the MARS API for sponsored suggestions."""

    icon_processor: IconProcessor
    base_url: str
    suggestion_url_path: str
    http_client: httpx.AsyncClient
    metrics_client: aiodogstatsd.Client
    # Cache the latest suggestion content.
    suggestion_content: SuggestionContent
    # ETag tracking per index for conditional fetching.
    etags: dict[SegmentKey, str]
    # Timestamp of the last successful 200-with-data response.
    last_new_data_at: float

    def __init__(
        self,
        base_url: str,
        icon_processor: IconProcessor,
        metrics_client: aiodogstatsd.Client,
        connect_timeout: float,
        request_timeout: float,
        suggestion_url_path: str = "data",
    ) -> None:
        """Initialize the MARS backend.

        Args:
            base_url: The base URL for the MARS API.
            icon_processor: The icon processor for handling favicons.
            metrics_client: The StatsD metrics client.
            connect_timeout: Timeout in seconds for establishing a connection.
            request_timeout: Timeout in seconds for a request.
            suggestion_url_path: The URL path for fetching suggestions.

        Raises:
            ValueError: If base_url is empty.
        """
        if not base_url:
            raise ValueError("The MARS 'base_url' parameter is not specified")

        self.base_url = base_url
        self.suggestion_url_path = suggestion_url_path
        self.icon_processor = icon_processor
        self.metrics_client = metrics_client
        self.http_client = create_http_client(
            connect_timeout=connect_timeout,
            request_timeout=request_timeout,
        )
        self.suggestion_content = SuggestionContent(
            index_manager=AmpIndexManager(),  # type: ignore[no-untyped-call]
            icons={},
        )
        self.etags = {}
        self.last_new_data_at = 0.0

    def _emit_index_metrics(self, key: SegmentKey) -> None:
        """Emit gauge metrics for the amp index after a successful build."""
        stats = self.suggestion_content.index_manager.stats(str(key))
        tags = {"index": str(key)}
        for name, value in stats.items():
            self.metrics_client.gauge(f"amp.index.{name}", value=value, tags=tags)

    async def fetch(self) -> SuggestionContent:
        """Fetch suggestions and icons from the MARS API.

        Builds the index keys, fetches suggestion data concurrently, builds
        indexes, then processes icons.

        Raises:
            MarsError: Failed request to the MARS API.
        """
        icons: dict[str, str] = {}
        icons_in_use: set[str] = set()

        # Deduplicate config lists (defensive against dynaconf_merge).
        countries: list[str] = list(dict.fromkeys(settings.mars.countries))
        form_factors: list[str] = list(dict.fromkeys(settings.mars.form_factors))

        keys = [
            SegmentKey(country, FormFactor[form_factor.upper()])
            for country in countries
            for form_factor in form_factors
        ]

        # Fetch suggestion data for all indexes concurrently.
        mars_suggestions = await self.get_suggestions(keys)

        # Every index returned 304 Not Modified — return cached content.
        if not mars_suggestions:
            return self.suggestion_content

        for key, raw_suggestions in mars_suggestions.items():
            try:
                self.suggestion_content.index_manager.build(str(key), raw_suggestions)
                icons_in_use = icons_in_use.union(
                    self.suggestion_content.index_manager.list_icons(str(key))
                )
                self._emit_index_metrics(key)
            except Exception as e:
                # Rebuild from a full fetch next sync, not a 304.
                self.etags.pop(key, None)
                logger.warning(
                    f"Unable to build index or get icons for {key}",
                    extra={"error message": f"{e}"},
                )

        # Process icons concurrently. MARS provides full CDN URLs in the
        # icon field, so we use them directly for re-hosting.
        icon_data: list[tuple[str, str]] = []
        tasks: list[Task[str]] = []

        for icon_url in icons_in_use:
            icon_data.append((icon_url, icon_url))

        try:
            async with asyncio.TaskGroup() as task_group:
                for _, url in icon_data:
                    tasks.append(task_group.create_task(self.icon_processor.process_icon_url(url)))
        except ExceptionGroup as eg:
            logger.error(f"Errors during icon processing: {eg}")

        for (icon_id, original_url), task in zip(icon_data, tasks):
            try:
                result = task.result()
                icons[icon_id] = result
            except Exception as e:
                logger.error(f"Error processing icon {icon_id}: {e}")
                icons[icon_id] = original_url

        self.suggestion_content.icons.update(icons)

        return self.suggestion_content

    async def get_suggestions(self, keys: list[SegmentKey]) -> dict[SegmentKey, str]:
        """Get suggestion data for all indexes concurrently.

        Iterate over the config-driven country x form_factor indexes. An index that fails is
        skipped, so it keeps serving from its last successful fetch.

        Args:
            keys: The indexes to fetch.

        Returns:
            The raw JSON text for each index that returned new data.

        Raises:
            MarsError: Every index failed to fetch.
        """
        tasks: list[tuple[SegmentKey, Task[str | None]]] = [
            (key, asyncio.create_task(self.get_suggestion_data(key))) for key in keys
        ]
        await gather([task for _, task in tasks])

        suggestions: dict[SegmentKey, str] = {}
        errors: list[BaseException] = []

        for key, task in tasks:
            if (error := task.exception()) is not None:
                errors.append(error)
                cause = error.__cause__
                status_code = (
                    cause.response.status_code
                    if isinstance(cause, httpx.HTTPStatusError)
                    else None
                )
                logger.warning(
                    f"Unable to fetch MARS suggestions for {key}",
                    extra={"error message": f"{error}", "status_code": status_code},
                )
                continue
            result = task.result()
            if result is not None:
                suggestions[key] = result

        if errors and len(errors) == len(tasks):
            raise MarsError(errors)

        return suggestions

    async def get_suggestion_data(self, key: SegmentKey) -> str | None:
        """Fetch suggestions for a single country/form_factor index.

        The MARS API returns ``{"suggestions": [...]}``. This method extracts
        the inner array and returns it as a JSON string suitable for
        ``AmpIndexManager.build()``.

        Adds ETag-based conditional fetching
        (HTTP ``If-None-Match`` / ``304 Not Modified``).

        Args:
            key: The index to fetch, also the key for ETag tracking.

        Returns:
            A JSON array string of suggestions, or None if not modified (304).

        Raises:
            MarsError: Failed request to the MARS API.
        """
        country = key.country
        form_factor = key.form_factor.name.lower()
        tags = {"country": country, "form_factor": form_factor}
        headers: dict[str, str] = {}
        if key in self.etags:
            headers["If-None-Match"] = self.etags[key]

        url = urljoin(self.base_url, self.suggestion_url_path)
        try:
            params = {"_test_padding": "true"} if settings.mars.send_test_padding else {}
            response = await self.http_client.get(
                url,
                params={"country": country, "form_factor": form_factor, **params},
                headers=headers,
            )

            if response.status_code == 304:
                self.metrics_client.increment(
                    "mars.fetch", tags={**tags, "status": "not_modified"}
                )
                return None

            response.raise_for_status()

            self.metrics_client.gauge(
                "mars.fetch.response_size_bytes",
                value=len(response.content),
                tags=tags,
            )

            # MARS wraps suggestions in {"suggestions": [...]}.
            # Extract the array for AmpIndexManager.build().
            try:
                data = response.json()
            except ValueError as exc:
                raise MarsError(f"Invalid JSON in response for {key}") from exc

            if "suggestions" not in data:
                raise MarsError(f"MARS response missing 'suggestions' key for {key}")

            # Saved only once the body is valid, so a rejected response is refetched in full.
            etag = response.headers.get("ETag")
            if etag:
                self.etags[key] = etag

            suggestions_list = data["suggestions"]
            if not suggestions_list:
                logger.warning(
                    f"MARS returned empty suggestions for {key}",
                )
                self.metrics_client.increment(
                    "mars.fetch", tags={**tags, "status": "empty_response"}
                )
                return None

            self.metrics_client.increment("mars.fetch", tags={**tags, "status": "success"})
            self.last_new_data_at = time.time()
            return json.dumps(suggestions_list)
        except httpx.HTTPError as error:
            self.metrics_client.increment("mars.fetch", tags={**tags, "status": "error"})
            raise MarsError(f"Failed to fetch suggestions for {key}") from error
