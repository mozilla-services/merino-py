# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""Unit tests for the finance provider module."""

import asyncio
import logging
import time
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from pydantic import HttpUrl
from pytest import LogCaptureFixture
from pytest_mock import MockerFixture
from starlette.exceptions import HTTPException

from merino.middleware.geolocation import Location
from merino.providers.suggest.custom_details import CustomDetails, PolygonDetails
from merino.providers.suggest.finance.backends.protocol import (
    FinanceBackend,
    FinanceManifest,
    GetManifestResultCode,
    PriceDetails,
    TickerMatch,
    TickerSnapshot,
    TickerSummary,
)
from merino.providers.suggest.finance.backends.polygon.errors import (
    PolygonError,
    PolygonErrorMessages,
)
from merino.providers.suggest.finance.backends.polygon.etf_ticker_company_mapping import (
    STOCKS_WIDGET_DEFAULT_ETFS,
)
from merino.providers.suggest.finance.provider import (
    Provider,
    BaseSuggestion,
    SuggestionRequest,
)


@pytest.fixture(name="geolocation")
def fixture_geolocation() -> Location:
    """Return a test Location."""
    return Location(
        country="CA",
        regions=["ON"],
        city="Toronto",
        dma=613,
        postal_code="M5G2B6",
    )


@pytest.fixture(name="ticker_snapshot")
def fixture_ticker_snapshot() -> TickerSnapshot:
    """Create a ticker snapshot object for AAPL."""
    return TickerSnapshot(
        ticker="DDOG",
        last_trade_price="100.5",
        todays_change_percent="1.5",
    )


@pytest.fixture(name="ticker_summary")
def fixture_ticker_summary() -> TickerSummary:
    """Return a test TickerSummary."""
    return TickerSummary(
        name="Apple Inc",
        ticker="DDOG",
        last_price="$100.5",
        last_price_details=PriceDetails(value="100.5", currency="USD"),
        todays_change_perc="1.5",
        query="DDOG stock",
        image_url=None,
        exchange="NASDAQ",
    )


@pytest.fixture(name="etf_ticker_summaries")
def fixture_etf_ticker_summaries() -> list[TickerSummary]:
    """Return a list of ETF ticker summaries."""
    return [
        TickerSummary(
            name="SPDR Dow Jones Industrial Average ETF Trust",
            ticker="DIA",
            last_price="$100.5",
            last_price_details=PriceDetails(value="100.5", currency="USD"),
            todays_change_perc="1.5",
            query="DIA stock",
            image_url=None,
            exchange="NYSE",
        ),
        TickerSummary(
            name="Invesco Dow Jones Industrial Average Dividend ETF",
            ticker="DJD",
            last_price="$100.5",
            last_price_details=PriceDetails(value="100.5", currency="USD"),
            todays_change_perc="1.5",
            query="DJD stock",
            image_url=None,
            exchange="NYSE",
        ),
        TickerSummary(
            name="Schwab US Dividend Equity ETF",
            ticker="SCHD",
            last_price="$100.5",
            last_price_details=PriceDetails(value="100.5", currency="USD"),
            todays_change_perc="1.5",
            query="SCHD stock",
            image_url=None,
            exchange="NYSE",
        ),
    ]


@pytest.fixture(name="backend_mock")
def fixture_backend_mock(mocker: MockerFixture) -> Any:
    """Create a FinanceBackend mock object."""
    return mocker.AsyncMock(spec=FinanceBackend)


@pytest.fixture(name="provider")
def fixture_provider(backend_mock: Any, statsd_mock: Any) -> Provider:
    """Create a finance Provider"""
    return Provider(
        backend=backend_mock,
        metrics_client=statsd_mock,
        name="finance",
        score=0.3,
        query_timeout_sec=0.2,
        search_query_timeout_sec=1.0,
        cron_interval_sec=60,
        resync_interval_sec=86400,
    )


def test_enabled_by_default(provider: Provider) -> None:
    """Test for the enabled_by_default method."""
    assert provider.enabled_by_default is False


def test_not_hidden_by_default(provider: Provider) -> None:
    """Test for the hidden method."""
    assert provider.hidden() is False


@pytest.mark.parametrize(
    ["query", "expected"],
    [
        ("   aapl stock   ", "aapl stock"),
        ("$aapl", "STOCK aapl"),
        ("$ aapl", "STOCK aapl"),
    ],
    ids=[
        "surrounding whitespace",
        "with space",
        "without space",
    ],
)
def test_normalize_query(provider: Provider, query: str, expected: str) -> None:
    """Test for the query normalization method to strip whitespace and replace dollar signs."""
    assert provider.normalize_query(query) == expected


def test_validate_fails_on_missing_query_param(
    provider: Provider,
    geolocation: Location,
) -> None:
    """Test that validate raises HTTP 400 when query is empty and source is not newtab."""
    with pytest.raises(HTTPException):
        provider.validate(SuggestionRequest(query="", geolocation=geolocation))


@pytest.mark.asyncio
async def test_query_ticker_summary_for_ticker_symbol_returned(
    backend_mock: Any,
    provider: Provider,
    statsd_mock: Any,
    ticker_summary: TickerSummary,
    ticker_snapshot: TickerSnapshot,
    geolocation: Location,
) -> None:
    """Test that the query method provides a valid finance suggestion when ticker symbol from query param is supported"""
    expected_suggestions: list[BaseSuggestion] = [
        BaseSuggestion(
            title="Finance Suggestion",
            url=HttpUrl(provider.url),
            provider=provider.name,
            is_sponsored=False,
            score=provider.score,
            custom_details=CustomDetails(polygon=PolygonDetails(values=[ticker_summary])),
        ),
    ]
    backend_mock.get_snapshots.return_value = [ticker_snapshot]
    backend_mock.get_ticker_summary.return_value = ticker_summary

    suggestions: list[BaseSuggestion] = await provider.query(
        SuggestionRequest(query="ddog", geolocation=geolocation)
    )

    assert suggestions == expected_suggestions
    # Verify non-newtab requests emit the latency metric with no source tag.
    statsd_mock.timeit.assert_called_once_with("polygon.provider.query.latency", tags={})


@pytest.mark.asyncio
async def test_query_ticker_summary_for_ticker_symbol_not_returned(
    provider: Provider,
    geolocation: Location,
) -> None:
    """Test that the query method provides no finance suggestion when ticker symbol from query param is not supported"""
    suggestions: list[BaseSuggestion] = await provider.query(
        SuggestionRequest(query="test", geolocation=geolocation)
    )

    assert suggestions == []


@pytest.mark.asyncio
async def test_query_ticker_summary_for_stock_keyword_returned(
    backend_mock: Any,
    provider: Provider,
    ticker_summary: TickerSummary,
    ticker_snapshot: TickerSnapshot,
    geolocation: Location,
) -> None:
    """Test that the query method provides a valid finance suggestion when the stock keyword from query param is supported"""
    expected_suggestions: list[BaseSuggestion] = [
        BaseSuggestion(
            title="Finance Suggestion",
            url=HttpUrl(provider.url),
            provider=provider.name,
            is_sponsored=False,
            score=provider.score,
            custom_details=CustomDetails(polygon=PolygonDetails(values=[ticker_summary])),
        ),
    ]
    backend_mock.get_snapshots.return_value = [ticker_snapshot]
    backend_mock.get_ticker_summary.return_value = ticker_summary

    suggestions: list[BaseSuggestion] = await provider.query(
        SuggestionRequest(query="apple stock", geolocation=geolocation)
    )

    assert suggestions == expected_suggestions


@pytest.mark.asyncio
async def test_query_ticker_summary_for_stock_keyword_not_returned(
    provider: Provider,
    geolocation: Location,
) -> None:
    """Test that the query method provides no finance suggestion when the stock keyword from query param is not supported"""
    suggestions: list[BaseSuggestion] = await provider.query(
        SuggestionRequest(query="bobs burgers stock", geolocation=geolocation)
    )

    assert suggestions == []


@pytest.mark.asyncio
async def test_query_ticker_summary_for_etf_keyword_returned(
    provider: Provider,
    geolocation: Location,
) -> None:
    """Test that the query method provides a valid finance suggestion when the ETF keyword from query param is supported"""
    suggestions: list[BaseSuggestion] = await provider.query(
        SuggestionRequest(query="dow jones industrial average", geolocation=geolocation)
    )

    # TODO: Add more assertions
    assert suggestions is not None


@pytest.mark.asyncio
async def test_query_ticker_summary_for_etf_keyword_not_returned(
    provider: Provider,
    geolocation: Location,
) -> None:
    """Test that the query method provides no finance suggestion when the ETF keyword from query param is not supported"""
    suggestions: list[BaseSuggestion] = await provider.query(
        SuggestionRequest(query="bobs burgers ETF stock", geolocation=geolocation)
    )

    assert suggestions == []


def test_validate_passes_for_newtab_with_empty_query(
    provider: Provider,
    geolocation: Location,
) -> None:
    """Test that validate does not raise when source is newtab and query is empty."""
    provider.validate(SuggestionRequest(query="", geolocation=geolocation, source="newtab"))


@pytest.mark.asyncio
async def test_query_returns_default_etfs_for_newtab_source_with_empty_query(
    backend_mock: Any,
    provider: Provider,
    statsd_mock: Any,
    geolocation: Location,
) -> None:
    """Test that query returns summaries for STOCKS_WIDGET_DEFAULT_ETFS when source is newtab and query is empty."""
    etf_snapshots = [
        TickerSnapshot(ticker=ticker, last_trade_price="100", todays_change_percent="+1.0")
        for ticker in STOCKS_WIDGET_DEFAULT_ETFS
    ]
    etf_summaries = [
        TickerSummary(
            ticker=ticker,
            name=f"{ticker} ETF",
            last_price="$100 USD",
            last_price_details=PriceDetails(value="100", currency="USD"),
            todays_change_perc="+1.0",
            query=f"{ticker} stock",
            image_url=None,
            exchange="NYSE",
        )
        for ticker in STOCKS_WIDGET_DEFAULT_ETFS
    ]
    backend_mock.get_snapshots.return_value = etf_snapshots
    backend_mock.get_ticker_summary.side_effect = etf_summaries

    suggestions: list[BaseSuggestion] = await provider.query(
        SuggestionRequest(query="", geolocation=geolocation, source="newtab")
    )

    backend_mock.get_snapshots.assert_awaited_once_with(STOCKS_WIDGET_DEFAULT_ETFS)
    assert len(suggestions) == 1
    assert suggestions[0].custom_details is not None
    assert suggestions[0].custom_details.polygon is not None
    values = suggestions[0].custom_details.polygon.values
    assert [s.ticker for s in values] == STOCKS_WIDGET_DEFAULT_ETFS

    # Verify that the source tag is tracked on default ETF requests from newtab.
    statsd_mock.timeit.assert_called_once_with(
        "polygon.provider.query.latency", tags={"source": "newtab"}
    )


@pytest.mark.parametrize(
    "query, expected_tickers",
    [
        ("ddog", ["DDOG"]),
        ("KLAR", ["KLAR"]),  # Outside the curated mappings; passed through as is.
        ("brk.b", ["BRK.B"]),
    ],
    ids=["mapped_symbol", "unmapped_symbol", "class_suffix"],
)
@pytest.mark.asyncio
async def test_query_newtab_resolves_symbols_directly(
    backend_mock: Any,
    provider: Provider,
    statsd_mock: Any,
    ticker_summary: TickerSummary,
    ticker_snapshot: TickerSnapshot,
    geolocation: Location,
    query: str,
    expected_tickers: list[str],
) -> None:
    """Test that a non-empty newtab query is resolved as one ticker symbol with one
    backend lookup, bypassing the curated mappings.
    """
    backend_mock.get_snapshots.return_value = [ticker_snapshot]
    backend_mock.get_ticker_summary.return_value = ticker_summary

    suggestions: list[BaseSuggestion] = await provider.query(
        SuggestionRequest(query=query, geolocation=geolocation, source="newtab")
    )

    backend_mock.get_snapshots.assert_awaited_once_with(expected_tickers)
    assert len(suggestions) == 1
    statsd_mock.timeit.assert_called_once_with(
        "polygon.provider.query.latency", tags={"source": "newtab"}
    )


@pytest.mark.parametrize("query", ["apple stock", "definitely not a ticker", "AAPL,KLAR"])
@pytest.mark.asyncio
async def test_query_newtab_non_symbol_query_returns_no_suggestion(
    backend_mock: Any,
    provider: Provider,
    geolocation: Location,
    query: str,
) -> None:
    """Test that newtab quote lookups accept one symbol only: keyword phrases, free
    text and symbol lists resolve to nothing without a backend call.
    """
    suggestions: list[BaseSuggestion] = await provider.query(
        SuggestionRequest(query=query, geolocation=geolocation, source="newtab")
    )

    assert suggestions == []
    backend_mock.get_snapshots.assert_not_awaited()


@pytest.mark.asyncio
async def test_query_urlbar_unmapped_ticker_returns_no_suggestion(
    backend_mock: Any,
    provider: Provider,
    geolocation: Location,
) -> None:
    """Test that urlbar queries stay gated on the curated mappings."""
    suggestions: list[BaseSuggestion] = await provider.query(
        SuggestionRequest(query="KLAR", geolocation=geolocation, source="urlbar")
    )

    assert suggestions == []
    backend_mock.get_snapshots.assert_not_awaited()


@pytest.mark.asyncio
async def test_query_ticker_search_returns_matches(
    backend_mock: Any,
    provider: Provider,
    statsd_mock: Any,
    geolocation: Location,
) -> None:
    """Test that a newtab ticker search returns one suggestion carrying the
    candidate matches under the polygon custom details.
    """
    matches = [
        TickerMatch(ticker="AAPL", name="Apple Inc.", exchange="NASDAQ", is_etf=False),
        TickerMatch(
            ticker="APLE", name="Apple Hospitality REIT, Inc.", exchange="NYSE", is_etf=False
        ),
    ]
    backend_mock.search_tickers.return_value = matches

    suggestions: list[BaseSuggestion] = await provider.query(
        SuggestionRequest(
            query="apple", geolocation=geolocation, source="newtab", request_type="ticker_search"
        )
    )

    backend_mock.search_tickers.assert_awaited_once_with("apple")
    backend_mock.get_snapshots.assert_not_awaited()
    assert [suggestion.custom_details for suggestion in suggestions] == [
        CustomDetails(polygon=PolygonDetails(values=[], matches=matches))
    ]
    statsd_mock.timeit.assert_called_once_with(
        "polygon.provider.search.latency", tags={"source": "newtab"}
    )


@pytest.mark.parametrize(
    "srequest_kwargs, backend_matches",
    [
        ({"query": "aaple", "source": "newtab"}, []),
        ({"query": "", "source": "newtab"}, None),
        ({"query": "klarna"}, None),  # Search is only served to the widget.
    ],
    ids=["no_matches", "empty_query", "not_newtab"],
)
@pytest.mark.asyncio
async def test_query_ticker_search_returns_no_suggestion(
    backend_mock: Any,
    provider: Provider,
    geolocation: Location,
    srequest_kwargs: dict[str, Any],
    backend_matches: list[TickerMatch] | None,
) -> None:
    """Test the ticker search requests that yield nothing. A None `backend_matches`
    means the backend must not be consulted at all.
    """
    backend_mock.search_tickers.return_value = backend_matches or []

    suggestions: list[BaseSuggestion] = await provider.query(
        SuggestionRequest(geolocation=geolocation, request_type="ticker_search", **srequest_kwargs)
    )

    assert suggestions == []
    backend_mock.get_snapshots.assert_not_awaited()
    if backend_matches is None:
        backend_mock.search_tickers.assert_not_awaited()


@pytest.mark.asyncio
async def test_query_ticker_search_allows_digit_queries(
    backend_mock: Any,
    provider: Provider,
    geolocation: Location,
) -> None:
    """Test that digit-bearing queries reach the backend: names like "3M" are
    legitimate finance searches, so ticker search applies no soft-PII gate.
    """
    backend_mock.search_tickers.return_value = [
        TickerMatch(ticker="MMM", name="3M Company", exchange="NYSE", is_etf=False)
    ]

    suggestions: list[BaseSuggestion] = await provider.query(
        SuggestionRequest(
            query="3m",
            geolocation=geolocation,
            source="newtab",
            request_type="ticker_search",
            is_soft_pii=True,
        )
    )

    backend_mock.search_tickers.assert_awaited_once_with("3m")
    assert len(suggestions) == 1


@pytest.mark.parametrize(
    "backend_method, srequest_kwargs",
    [
        ("get_snapshots", {"query": "KLAR", "source": "newtab"}),
        (
            "search_tickers",
            {"query": "apple", "source": "newtab", "request_type": "ticker_search"},
        ),
    ],
    ids=["quote", "ticker_search"],
)
@pytest.mark.asyncio
async def test_query_propagates_backend_errors_for_circuit_breaker(
    backend_mock: Any,
    provider: Provider,
    geolocation: Location,
    backend_method: str,
    srequest_kwargs: dict[str, Any],
) -> None:
    """Widget queries should propagate backend errors so the circuit breaker can observe them."""
    getattr(backend_mock, backend_method).side_effect = PolygonError(
        PolygonErrorMessages.HTTP_REQUEST_ERROR, operation="snapshot", detail="500"
    )

    with pytest.raises(PolygonError):
        await provider.query(SuggestionRequest(geolocation=geolocation, **srequest_kwargs))


@pytest.mark.asyncio
async def test_query_urlbar_swallows_backend_errors(
    backend_mock: Any,
    provider: Provider,
    geolocation: Location,
    caplog: LogCaptureFixture,
) -> None:
    """Urlbar queries keep their original contract: a backend failure is logged
    and yields no suggestion instead of reaching the circuit breaker.
    """
    caplog.set_level(logging.WARNING)
    backend_mock.get_snapshots.side_effect = PolygonError(
        PolygonErrorMessages.HTTP_REQUEST_ERROR, operation="snapshot", detail="500"
    )

    suggestions = await provider.query(SuggestionRequest(query="ddog", geolocation=geolocation))

    assert suggestions == []
    assert [record.message for record in caplog.records] == [
        "Exception occurred for Polygon provider: Polygon snapshot request failed: 500"
    ]


@pytest.mark.parametrize(
    "source, request_type, expected_timeout",
    [
        ("newtab", "ticker_search", 1.0),
        ("urlbar", "ticker_search", 0.2),
        ("newtab", None, 0.2),
        ("urlbar", None, 0.2),
    ],
    ids=["widget_ticker_search", "ticker_search_without_newtab", "widget_quote", "urlbar"],
)
def test_query_timeout_sec_for(
    provider: Provider,
    geolocation: Location,
    source: str,
    request_type: str | None,
    expected_timeout: float,
) -> None:
    """Test that only widget ticker searches get the search timeout: the wider
    budget must not be claimable by request_type alone.
    """
    srequest = SuggestionRequest(
        query="apple", geolocation=geolocation, source=source, request_type=request_type
    )

    assert provider.query_timeout_sec_for(srequest) == expected_timeout


# TODO add test for when backend.get_snapshots returns []


def test_get_image_url_for_ticker_found(provider: Provider):
    """Test that get_image_url_for_ticker returns the correct URL
    when the ticker is present in the manifest.
    """
    provider.manifest_data = FinanceManifest(tickers={"AAPL": "https://cdn.example.com/aapl.png"})

    result = provider.get_image_url_for_ticker("AAPL")
    assert result == HttpUrl("https://cdn.example.com/aapl.png")


def test_get_image_url_for_ticker_found_case_insensitive(provider: Provider):
    """Test that get_image_url_for_ticker handles lowercase input
    and still returns the correct URL.
    """
    provider.manifest_data = FinanceManifest(tickers={"AAPL": "https://cdn.example.com/aapl.png"})

    result = provider.get_image_url_for_ticker("aapl")
    assert result == HttpUrl("https://cdn.example.com/aapl.png")


def test_get_image_url_for_ticker_not_found(provider: Provider):
    """Test that get_image_url_for_ticker returns an empty string
    when the ticker is not in the manifest.
    """
    provider.manifest_data = FinanceManifest(
        tickers={"GOOGL": "https://cdn.example.com/googl.png"}
    )

    result = provider.get_image_url_for_ticker("AAPL")
    assert result is None


def test_get_image_url_for_ticker_empty_manifest(provider: Provider):
    """Test that get_image_url_for_ticker returns an empty string
    when the manifest is empty.
    """
    provider.manifest_data = FinanceManifest(tickers={})
    result = provider.get_image_url_for_ticker("AAPL")
    assert result is None


@pytest.mark.asyncio
async def test_query_appends_image_url_to_summary(
    backend_mock: Any,
    provider: Provider,
    geolocation: Location,
    ticker_snapshot: TickerSnapshot,
    ticker_summary: TickerSummary,
) -> None:
    """Test that the query method passes the correct image_url and includes it in the TickerSummary."""
    ticker = "DDOG"

    image_url = HttpUrl("https://cdn.example.com/aapl.png")
    provider.manifest_data = FinanceManifest(tickers={ticker: image_url})

    ticker_summary.image_url = image_url
    backend_mock.get_snapshots.return_value = [ticker_snapshot]
    backend_mock.get_ticker_summary.return_value = ticker_summary

    suggestions: list[BaseSuggestion] = await provider.query(
        SuggestionRequest(query=ticker, geolocation=geolocation)
    )

    assert len(suggestions) == 1
    suggestion = suggestions[0]
    assert suggestion.custom_details is not None
    assert suggestion.custom_details.polygon is not None
    summary = suggestion.custom_details.polygon.values[0]

    assert summary.ticker == ticker
    assert summary.image_url == image_url


def test_should_fetch_respects_interval(provider: Provider):
    """Test that _should_fetch returns False if not enough time has passed."""
    provider.last_fetch_at = time.time()
    provider.last_fetch_failure_at = None

    assert provider._should_fetch() is False


def test_should_fetch_after_interval(provider: Provider):
    """Test that _should_fetch returns True after interval has passed."""
    provider.last_fetch_at = time.time() - 87000  # > resync_interval_sec
    provider.last_fetch_failure_at = None

    assert provider._should_fetch() is True


def test_should_fetch_skips_after_failure(provider: Provider):
    """Test that _should_fetch returns False if a recent failure occurred."""
    provider.last_fetch_at = time.time() - 87000
    provider.last_fetch_failure_at = time.time() - 100  # failure < 1hr ago

    assert provider._should_fetch() is False


@pytest.mark.asyncio
async def test_fetch_manifest_sets_last_fetch_and_clears_failure(provider, mocker):
    """Ensure _fetch_manifest updates last_fetch_at and clears last_fetch_failure_at on success."""
    mock_manifest = FinanceManifest(tickers={"AAPL": "https://cdn.example.com/aapl.png"})
    mocker.patch.object(
        provider.backend,
        "fetch_manifest_data",
        return_value=(GetManifestResultCode.SUCCESS, mock_manifest),
    )
    provider.last_fetch_failure_at = time.time() - 500

    before = time.time()
    await provider._fetch_manifest()
    after = time.time()

    assert provider.last_fetch_at >= before and provider.last_fetch_at <= after
    assert provider.last_fetch_failure_at is None


@pytest.mark.asyncio
async def test_fetch_manifest_sets_last_failure_on_error(provider, mocker):
    """Ensure _fetch_manifest sets last_fetch_failure_at if backend fails."""
    mocker.patch.object(
        provider.backend,
        "fetch_manifest_data",
        return_value=(GetManifestResultCode.FAIL, None),
    )

    await provider._fetch_manifest()
    assert provider.last_fetch_failure_at is not None


@pytest.mark.asyncio
async def test_initialize_runs_cron_and_fetch_when_gcs_enabled(provider):
    """Initialize should call _fetch_manifest and create cron job when GCS is enabled."""
    with (
        patch("merino.providers.suggest.finance.provider.settings") as mock_settings,
        patch.object(provider, "_fetch_manifest", new=AsyncMock()) as mock_fetch_manifest,
        patch("asyncio.create_task", wraps=asyncio.create_task) as mock_create_task,
        patch("merino.providers.suggest.finance.provider.cron.Job") as mock_job,
    ):
        mock_settings.image_gcs.gcs_enabled = True

        mock_job_instance = AsyncMock(name="mock_cron_job")
        mock_job.return_value = mock_job_instance

        await provider.initialize()

        mock_fetch_manifest.assert_awaited_once()

        mock_job.assert_called_once_with(
            name="fetch_polygon_manifest",
            interval=provider.cron_interval_sec,
            condition=provider._should_fetch,
            task=provider._fetch_manifest,
        )

        mock_create_task.assert_called_once()
        args, _ = mock_create_task.call_args
        called_arg = args[0]
        assert asyncio.iscoroutine(called_arg)
        assert hasattr(provider, "cron_task_fetch")


@pytest.mark.asyncio
async def test_initialize_does_not_run_when_gcs_disabled(provider):
    """Initialize should skip _fetch_manifest and cron creation when GCS is disabled."""
    with (
        patch("merino.providers.suggest.finance.provider.settings") as mock_settings,
        patch.object(provider, "_fetch_manifest", new=AsyncMock()) as mock_fetch_manifest,
        patch("asyncio.create_task", wraps=asyncio.create_task) as mock_create_task,
        patch("merino.providers.suggest.finance.provider.cron.Job") as mock_job,
    ):
        mock_settings.image_gcs.gcs_enabled = False

        await provider.initialize()

        mock_fetch_manifest.assert_not_awaited()
        mock_create_task.assert_not_called()
        mock_job.assert_not_called()
        assert not hasattr(provider, "cron_task_fetch")
