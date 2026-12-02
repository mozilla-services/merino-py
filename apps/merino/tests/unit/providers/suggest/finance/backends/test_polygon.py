# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""Unit tests for the Polygon backend module."""

import hashlib
import orjson
import logging
from pydantic import HttpUrl
import pytest
from unittest.mock import AsyncMock, MagicMock, call
from httpx import AsyncClient, HTTPStatusError, ReadTimeout, Request, Response
from pytest_mock import MockerFixture
from typing import Any, Awaitable, Callable, cast
from merino.cache.redis import RedisAdapter
from merino.utils.gcs.gcs_uploader import GcsUploader
from merino.utils.gcs.models import Image
from tests.types import FilterCaplogFixture
from pytest import LogCaptureFixture
from merino.configs import settings
from redis.asyncio import Redis

from merino.providers.suggest.finance.backends.polygon.backend import (
    SNAPSHOT_REQUEST_TIMEOUT_SEC,
    TICKER_SEARCH_UPSTREAM_LIMIT,
    PolygonBackend,
)
from merino.providers.suggest.finance.backends.polygon.errors import (
    PolygonError,
    PolygonErrorMessages,
)
from merino.providers.suggest.finance.backends.protocol import (
    FinanceManifest,
    GetManifestResultCode,
    PriceDetails,
    TickerSnapshot,
    TickerSummary,
)


URL_SINGLE_TICKER_SNAPSHOT = settings.polygon.url_single_ticker_snapshot
URL_SINGLE_TICKER_OVERVIEW = settings.polygon.url_single_ticker_overview
URL_REFERENCE_TICKERS = settings.polygon.url_reference_tickers
TICKER_TTL_SEC = settings.providers.polygon.cache_ttls.ticker_ttl_sec


@pytest.fixture(name="mock_gcs_uploader")
def fixture_mock_gcs_uploader(mocker) -> GcsUploader:
    """Create a mock GcsUploader instance."""
    mock_uploader = MagicMock()

    mock_uploader.bucket_name = "test-bucket"
    mock_uploader.cdn_hostname = "cdn.example.com"

    mock_uploader._get_public_url.return_value = "https://cdn.example.com/fake.png"
    mock_uploader.upload_image.return_value = "https://cdn.example.com/fake.png"

    mock_blob = mocker.MagicMock()
    mock_bucket = mocker.MagicMock()
    mock_bucket.blob.return_value = mock_blob
    mock_storage_client = mocker.MagicMock()
    mock_storage_client.bucket.return_value = mock_bucket
    mock_uploader.storage_client = mock_storage_client

    return cast(GcsUploader, mock_uploader)


@pytest.fixture(name="redis_mock_cache_miss")
def fixture_redis_mock_cache_miss(mocker: MockerFixture) -> Any:
    """Create a Redis client mock object for testing."""

    async def mock_get(key) -> Any:
        return None

    async def mock_set(key, value, **kwargs) -> Any:
        return None

    async def script_callable(keys, args, readonly) -> list:
        return []

    def mock_register_script(script) -> Callable[[list, list, bool], Awaitable[list]]:
        return script_callable

    mock = mocker.AsyncMock(spec=Redis)
    mock.get.side_effect = mock_get
    mock.set.side_effect = mock_set
    mock.register_script.side_effect = mock_register_script
    return mock


@pytest.fixture(name="polygon_parameters")
def fixture_polygon_parameters(
    mocker: MockerFixture,
    statsd_mock: Any,
    redis_mock_cache_miss: AsyncMock,
    mock_gcs_uploader,
) -> dict[str, Any]:
    """Create constructor parameters for Polygon backend module."""
    return {
        "api_key": "api_key",
        "metrics_client": statsd_mock,
        "http_client": mocker.AsyncMock(spec=AsyncClient),
        "metrics_sample_rate": 1,
        "url_param_api_key": "apiKey",
        "url_single_ticker_snapshot": URL_SINGLE_TICKER_SNAPSHOT,
        "url_single_ticker_overview": URL_SINGLE_TICKER_OVERVIEW,
        "url_reference_tickers": URL_REFERENCE_TICKERS,
        "gcs_uploader": mock_gcs_uploader,
        "cache": RedisAdapter(redis_mock_cache_miss),
        "ticker_ttl_sec": TICKER_TTL_SEC,
    }


@pytest.fixture(name="polygon")
def fixture_polygon(
    polygon_parameters: dict[str, Any],
    mocker: MockerFixture,
) -> PolygonBackend:
    """Create a Polygon backend module object."""
    mock_filemanager = mocker.MagicMock()
    mocker.patch(
        "merino.providers.suggest.finance.backends.polygon.backend.PolygonFilemanager",
        return_value=mock_filemanager,
    )
    return PolygonBackend(**polygon_parameters)


@pytest.fixture(name="single_ticker_snapshot_response")
def fixture_single_ticker_snapshot_response() -> dict[str, Any]:
    """Sample response for single ticker snapshot request."""
    return {
        "request_id": "657e430f1ae768891f018e08e03598d8",
        "status": "OK",
        "ticker": {
            "day": {
                "c": 120.4229,
                "h": 120.53,
                "l": 118.81,
                "o": 119.62,
                "v": 28727868,
                "vw": 119.725,
            },
            "lastQuote": {
                "P": 120.47,
                "S": 4,
                "p": 120.46,
                "s": 8,
                "t": 1605195918507251700,
            },
            "lastTrade": {
                "c": [14, 41],
                "i": "4046",
                "p": 120.47,
                "s": 236,
                "t": 1605195918306274000,
                "x": 10,
            },
            "min": {
                "av": 28724441,
                "c": 120.4201,
                "h": 120.468,
                "l": 120.37,
                "n": 762,
                "o": 120.435,
                "t": 1684428720000,
                "v": 270796,
                "vw": 120.4129,
            },
            "prevDay": {
                "c": 119.49,
                "h": 119.63,
                "l": 116.44,
                "o": 117.19,
                "v": 110597265,
                "vw": 118.4998,
            },
            "ticker": "AAPL",
            "todaysChange": 0.98,
            "todaysChangePerc": 0.82,
            "updated": 1605195918306274000,
        },
    }


@pytest.fixture(name="ticker_snapshot")
def fixture_ticker_snapshot() -> TickerSnapshot:
    """Create a ticker snapshot object for AAPL."""
    # these values are based on the above single_ticker_snapshot_response fixture.
    return TickerSnapshot(
        ticker="AAPL",
        last_trade_price="120.47",
        todays_change_percent="0.82",
    )


@pytest.fixture(name="ticker_summary")
def fixture_ticker_summary() -> TickerSummary:
    """Create a ticker summary object for AAPL."""
    # these values are based on the above ticker_snapshot fixture.
    return TickerSummary(
        ticker="AAPL",
        name="Apple Inc",
        last_price="$120.47 USD",
        last_price_details=PriceDetails(value="120.47", currency="USD"),
        todays_change_perc="0.82",
        query="AAPL stock",
        image_url=None,
        exchange="NASDAQ",
    )


@pytest.fixture
def sample_image() -> Image:
    """Return a sample image object"""
    return Image(content=b"fake-image-bytes", content_type="image/png")


@pytest.mark.asyncio
async def test_fetch_ticker_snapshot_success(
    polygon: PolygonBackend, single_ticker_snapshot_response: dict[str, Any]
) -> None:
    """Test fetch_ticker_snapshot method. Should return valid response json."""
    client_mock: AsyncMock = cast(AsyncMock, polygon.http_client)

    ticker = "AAPL"
    base_url = "https://api.polygon.io/apiKey=api_key"
    snapshot_endpoint = URL_SINGLE_TICKER_SNAPSHOT.format(ticker=ticker)

    # Mock metrics client.
    polygon.metrics_client = MagicMock()

    client_mock.get.return_value = Response(
        status_code=200,
        content=orjson.dumps(single_ticker_snapshot_response),
        request=Request(method="GET", url=(f"{base_url}{snapshot_endpoint}")),
    )

    actual = await polygon.fetch_ticker_snapshot(ticker)

    assert actual == single_ticker_snapshot_response
    client_mock.get.assert_awaited_once_with(
        URL_SINGLE_TICKER_SNAPSHOT,
        params={"ticker": "AAPL", "apiKey": "api_key"},
        timeout=SNAPSHOT_REQUEST_TIMEOUT_SEC,
    )
    polygon.metrics_client.timeit.assert_called_once_with("polygon.request.snapshot.get.latency")


@pytest.mark.parametrize(
    "request_upstream, operation",
    [
        (lambda polygon: polygon.fetch_ticker_snapshot("AAPL"), "snapshot"),
        # A multi-word query issues only the search request.
        (lambda polygon: polygon.search_tickers("apple inc"), "search"),
    ],
    ids=["snapshot", "ticker_search"],
)
@pytest.mark.asyncio
async def test_upstream_http_error_raises_polygon_error(
    polygon: PolygonBackend,
    caplog: LogCaptureFixture,
    filter_caplog: FilterCaplogFixture,
    request_upstream: Callable[[PolygonBackend], Awaitable[Any]],
    operation: str,
) -> None:
    """Test that an upstream HTTP failure is logged once, counted, and raised as a
    PolygonError so the provider's circuit breaker can observe it.
    """
    caplog.set_level(logging.WARNING)
    client_mock: AsyncMock = cast(AsyncMock, polygon.http_client)
    polygon.metrics_client = MagicMock()
    client_mock.get.return_value = Response(
        status_code=500,
        content=b"",
        request=Request(method="GET", url="https://api.polygon.io"),
    )

    with pytest.raises(PolygonError):
        await request_upstream(polygon)

    records = filter_caplog(
        caplog.records, "merino.providers.suggest.finance.backends.polygon.backend"
    )
    assert [record.message for record in records] == [
        f"Polygon {operation} request failed: 500 Internal Server Error"
    ]
    polygon.metrics_client.increment.assert_has_calls(
        [
            call(f"polygon.request.{operation}.get"),
            call(f"polygon.request.{operation}.get.failed"),
        ],
        any_order=False,
    )


@pytest.mark.asyncio
async def test_fetch_ticker_snapshot_raises_for_timeout(
    polygon: PolygonBackend,
    caplog: LogCaptureFixture,
    filter_caplog: FilterCaplogFixture,
) -> None:
    """Test fetch_ticker_snapshot method. A timed out request should raise PolygonError too."""
    caplog.set_level(logging.WARNING)

    client_mock: AsyncMock = cast(AsyncMock, polygon.http_client)
    client_mock.get.side_effect = ReadTimeout("timed out")

    # Mock metrics client.
    polygon.metrics_client = MagicMock()

    with pytest.raises(PolygonError):
        await polygon.fetch_ticker_snapshot("AAPL")

    records = filter_caplog(
        caplog.records, "merino.providers.suggest.finance.backends.polygon.backend"
    )
    assert [record.message for record in records] == [
        "Polygon snapshot request failed: ReadTimeout"
    ]
    polygon.metrics_client.increment.assert_any_call("polygon.request.snapshot.get.failed")


@pytest.mark.asyncio
async def test_upstream_undecodable_body_raises_polygon_error(
    polygon: PolygonBackend,
    caplog: LogCaptureFixture,
    filter_caplog: FilterCaplogFixture,
) -> None:
    """Test that a 200 with a non-JSON body is logged, counted, and raised as a
    PolygonError, the same as any other upstream failure.
    """
    caplog.set_level(logging.WARNING)
    client_mock: AsyncMock = cast(AsyncMock, polygon.http_client)
    polygon.metrics_client = MagicMock()
    client_mock.get.return_value = Response(
        status_code=200,
        content=b"<html>service unavailable</html>",
        request=Request(method="GET", url="https://api.polygon.io"),
    )

    with pytest.raises(PolygonError):
        await polygon.fetch_ticker_snapshot("AAPL")

    records = filter_caplog(
        caplog.records, "merino.providers.suggest.finance.backends.polygon.backend"
    )
    assert [record.message for record in records] == [
        "Polygon snapshot request failed: JSONDecodeError"
    ]
    polygon.metrics_client.increment.assert_has_calls(
        [call("polygon.request.snapshot.get"), call("polygon.request.snapshot.get.failed")]
    )


@pytest.mark.asyncio
async def test_search_tickers_does_not_convert_bugs_to_backend_errors(
    polygon: PolygonBackend, mocker: MockerFixture
) -> None:
    """Test that only upstream failures become PolygonError: a programming error
    inside the search tasks surfaces as itself instead of feeding the breaker.
    """
    mocker.patch.object(
        polygon, "_fetch_reference_tickers", side_effect=TypeError("extractor bug")
    )

    with pytest.raises(ExceptionGroup) as exc_info:
        await polygon.search_tickers("apple")

    assert any(isinstance(error, TypeError) for error in exc_info.value.exceptions)


def _reference_tickers_responder(
    search_results: list[dict[str, Any]], exact_results: list[dict[str, Any]]
) -> Callable[..., Response]:
    """Answer reference tickers requests: `search` params get search_results,
    exact `ticker` params get exact_results.
    """

    def responder(url: str, params: dict[str, str], timeout: float) -> Response:
        results = search_results if "search" in params else exact_results
        return Response(
            status_code=200,
            content=orjson.dumps({"results": results, "status": "OK"}),
            request=Request(method="GET", url="https://api.polygon.io/v3/reference/tickers"),
        )

    return responder


@pytest.mark.parametrize(
    "query, search_results, exact_results, expected_tickers, expected_lookups",
    [
        # A symbol-shaped name runs both lookups; the exact hit is deduplicated and first.
        (
            "apple",
            [("AAPL", "Apple Inc."), ("PAPL", "Pineapple Financial Inc.")],
            [("AAPL", "Apple Inc.")],
            ["AAPL", "PAPL"],
            {"search", "ticker"},
        ),
        # Searching "EA" matches "ea" anywhere in a name and the API truncates
        # alphabetically, so the EA ticker itself may be absent from search results.
        (
            "EA",
            [("AACG", "ATA Creativity Global"), ("ABFL", "Abacus FCF Leaders ETF")],
            [("EA", "Electronic Arts Inc.")],
            ["EA", "AACG", "ABFL"],
            {"search", "ticker"},
        ),
        # Free text that cannot be a symbol issues only the search request.
        (
            "berkshire hathaway",
            [("BRK.B", "Berkshire Hathaway Inc.")],
            [],
            ["BRK.B"],
            {"search"},
        ),
        # Below the minimum query length only the exact lookup runs.
        (
            "F",
            [("FORD", "Forward Industries, Inc.")],
            [("F", "Ford Motor Company")],
            ["F"],
            {"ticker"},
        ),
    ],
    ids=["symbol_shaped_name", "exact_hit_outside_search_window", "free_text", "short_query"],
)
@pytest.mark.asyncio
async def test_search_tickers(
    polygon: PolygonBackend,
    search_result: Callable[..., dict[str, Any]],
    query: str,
    search_results: list[tuple[str, str]],
    exact_results: list[tuple[str, str]],
    expected_tickers: list[str],
    expected_lookups: set[str],
) -> None:
    """Test search_tickers: which upstream lookups a query triggers and how their
    results are merged and ranked.
    """
    client_mock: AsyncMock = cast(AsyncMock, polygon.http_client)
    client_mock.get.side_effect = _reference_tickers_responder(
        search_results=[search_result(*args) for args in search_results],
        exact_results=[search_result(*args) for args in exact_results],
    )

    matches = await polygon.search_tickers(query)

    assert [match.ticker for match in matches] == expected_tickers

    requests = [c.kwargs["params"] for c in client_mock.get.await_args_list]
    assert {
        "search" if "search" in params else "ticker" for params in requests
    } == expected_lookups
    for params in requests:
        assert params["market"] == "stocks"
        assert params["active"] == "true"
        assert params["apiKey"] == "api_key"
        if "search" in params:
            assert params["search"] == query
            assert params["limit"] == str(TICKER_SEARCH_UPSTREAM_LIMIT)
        else:
            assert params["ticker"] == query.upper()


@pytest.mark.asyncio
async def test_get_ticker_summary_success(
    polygon: PolygonBackend,
    single_ticker_snapshot_response: dict[str, Any],
    ticker_snapshot: TickerSnapshot,
    ticker_summary: TickerSummary,
) -> None:
    """Test get_ticker_summary method. Should return valid TickerSummary object."""
    client_mock: AsyncMock = cast(AsyncMock, polygon.http_client)

    ticker = "AAPL"
    base_url = "https://api.polygon.io/apiKey=api_key"
    snapshot_endpoint = URL_SINGLE_TICKER_SNAPSHOT.format(ticker=ticker)

    client_mock.get.return_value = Response(
        status_code=200,
        content=orjson.dumps(single_ticker_snapshot_response),
        request=Request(method="GET", url=(f"{base_url}{snapshot_endpoint}")),
    )

    expected = ticker_summary
    actual = polygon.get_ticker_summary(ticker_snapshot, ticker_summary.image_url)

    assert actual is not None
    assert actual == expected


@pytest.mark.asyncio
async def test_get_snapshots_success(
    mocker,
    polygon: PolygonBackend,
    single_ticker_snapshot_response: dict[str, Any],
) -> None:
    """Test get_snapshots method. Mocks the fetch_ticker_snapshot and extract_snapshot_if_valid methods.
    Asserts on all three valid snapshots. Also asserts on metric not emitted for invalid snapshot.
    """
    tickers = ["AAPL", "MSFT", "TSLA"]
    snapshots = [
        TickerSnapshot(ticker=t, last_trade_price="120.47", todays_change_percent="0.82")
        for t in tickers
    ]

    # Mocking the fetch_ticker_snapshot method to return single_ticker_snapshot_response fixture for two of the calls.
    fetch_mock = mocker.patch.object(
        polygon,
        "fetch_ticker_snapshot",
        side_effect=[
            single_ticker_snapshot_response,  # -> valid
            single_ticker_snapshot_response,  # -> valid
            single_ticker_snapshot_response,  # -> valid
        ],
    )

    # Patch extract_snapshot_if_valid to map payloads -> snapshots/None.
    extract_mock = mocker.patch(
        "merino.providers.suggest.finance.backends.polygon.backend.extract_snapshot_if_valid",
        side_effect=snapshots,
    )

    # Mock metrics client.
    polygon.metrics_client = MagicMock()
    increment_metric_mock = polygon.metrics_client.increment

    # Call the method being tested.
    result = await polygon.get_snapshots(tickers)

    # Asserts
    increment_metric_mock.assert_called_once_with("polygon.snapshot.cache.miss")
    assert [s.ticker for s in result] == ["AAPL", "MSFT", "TSLA"]

    assert fetch_mock.await_count == 3
    assert fetch_mock.await_args_list == [call("AAPL"), call("MSFT"), call("TSLA")]

    assert extract_mock.call_count == 3


@pytest.mark.asyncio
async def test_get_snapshots_success_and_fail(
    mocker,
    polygon: PolygonBackend,
    single_ticker_snapshot_response: dict[str, Any],
) -> None:
    """Test get_snapshots method. Mocks the fetch_ticker_snapshot and extract_snapshot_if_valid methods.
    Asserts on two valid snapshots and one invalid. Also asserts on metric emitted for invalid.
    """
    tickers = ["AAPL", "MSFT", "TSLA"]
    aapl_snap = TickerSnapshot(
        ticker="AAPL", last_trade_price="120.47", todays_change_percent="0.82"
    )
    tsla_snap = TickerSnapshot(
        ticker="TSLA", last_trade_price="200.00", todays_change_percent="1.50"
    )

    # Mocking the fetch_ticker_snapshot method to return single_ticker_snapshot_response fixture
    # for all three calls; extract_snapshot_if_valid below decides which ones are valid.
    fetch_mock = mocker.patch.object(
        polygon,
        "fetch_ticker_snapshot",
        side_effect=[
            single_ticker_snapshot_response,  # -> valid
            single_ticker_snapshot_response,  # -> invalid
            single_ticker_snapshot_response,  # -> valid
        ],
    )

    # Patch extract_snapshot_if_valid to map payloads -> snapshots/None.
    extract_mock = mocker.patch(
        "merino.providers.suggest.finance.backends.polygon.backend.extract_snapshot_if_valid",
        side_effect=[aapl_snap, None, tsla_snap],
    )

    # Mock metrics client.
    polygon.metrics_client = MagicMock()
    increment_metric_mock = polygon.metrics_client.increment

    # Call the method being tested.
    result = await polygon.get_snapshots(tickers)

    # Asserts — using distinct ticker snapshots to verify results are returned in the requested order.
    assert [s.ticker for s in result] == ["AAPL", "TSLA"]

    assert fetch_mock.await_count == 3
    assert fetch_mock.await_args_list == [call("AAPL"), call("MSFT"), call("TSLA")]

    assert extract_mock.call_count == 3

    increment_metric_mock.assert_has_calls(
        [call("polygon.snapshot.cache.miss"), call("polygon.snapshot.invalid")],
        any_order=False,
    )


@pytest.mark.asyncio
async def test_get_snapshots_full_cache_hit(
    mocker,
    polygon: PolygonBackend,
) -> None:
    """Test get_snapshots when all tickers are in the cache. No API calls should be made."""
    tickers = ["AAPL", "MSFT"]
    aapl_snap = TickerSnapshot(
        ticker="AAPL", last_trade_price="150.00", todays_change_percent="0.50"
    )
    msft_snap = TickerSnapshot(
        ticker="MSFT", last_trade_price="300.00", todays_change_percent="-0.20"
    )

    # Mocking cache to return both tickers.
    mocker.patch.object(
        polygon,
        "get_snapshots_from_cache",
        return_value=[(aapl_snap, 300), (msft_snap, 300)],
    )
    fetch_mock = mocker.patch.object(polygon, "fetch_ticker_snapshot")
    store_mock = mocker.patch.object(polygon, "store_snapshots_in_cache")

    # Mock metrics client.
    polygon.metrics_client = MagicMock()
    increment_mock = polygon.metrics_client.increment

    # Call the method being tested.
    result = await polygon.get_snapshots(tickers)

    # Asserts
    increment_mock.assert_called_once_with("polygon.snapshot.cache.hit")
    fetch_mock.assert_not_awaited()
    store_mock.assert_awaited_once_with([])
    assert [s.ticker for s in result] == ["AAPL", "MSFT"]


@pytest.mark.asyncio
async def test_get_snapshots_partial_cache_hit(
    mocker,
    polygon: PolygonBackend,
    single_ticker_snapshot_response: dict[str, Any],
) -> None:
    """Test get_snapshots with partial cache: AAPL is cached, MSFT and TSLA are fetched."""
    tickers = ["AAPL", "MSFT", "TSLA"]
    aapl_snap = TickerSnapshot(
        ticker="AAPL", last_trade_price="150.00", todays_change_percent="0.50"
    )
    msft_snap = TickerSnapshot(
        ticker="MSFT", last_trade_price="300.00", todays_change_percent="-0.20"
    )
    tsla_snap = TickerSnapshot(
        ticker="TSLA", last_trade_price="200.00", todays_change_percent="1.50"
    )

    # Mocking cache to return only AAPL.
    mocker.patch.object(
        polygon,
        "get_snapshots_from_cache",
        return_value=[(aapl_snap, 300)],
    )

    # Mocking the fetch_ticker_snapshot method to return the generic single_ticker_snapshot_response
    # fixture for the missed tickers, not the specific ticker snapshots defined above.
    # The specific snapshots are returned by extract_snapshot_if_valid below.
    fetch_mock = mocker.patch.object(
        polygon,
        "fetch_ticker_snapshot",
        side_effect=[single_ticker_snapshot_response, single_ticker_snapshot_response],
    )

    # Patch extract_snapshot_if_valid to map the generic payloads -> specific ticker snapshots.
    mocker.patch(
        "merino.providers.suggest.finance.backends.polygon.backend.extract_snapshot_if_valid",
        side_effect=[msft_snap, tsla_snap],
    )
    store_mock = mocker.patch.object(polygon, "store_snapshots_in_cache")

    # Mock metrics client.
    polygon.metrics_client = MagicMock()
    increment_mock = polygon.metrics_client.increment

    # Call the method being tested.
    result = await polygon.get_snapshots(tickers)

    # Asserts
    increment_mock.assert_called_once_with("polygon.snapshot.cache.partial_hit")

    # Only MSFT and TSLA should be fetched from API.
    assert fetch_mock.await_count == 2
    assert fetch_mock.await_args_list == [call("MSFT"), call("TSLA")]

    # Only newly fetched snapshots should be cached.
    store_mock.assert_awaited_once_with([msft_snap, tsla_snap])

    # Results are in the original requested order.
    assert [s.ticker for s in result] == ["AAPL", "MSFT", "TSLA"]


@pytest.mark.asyncio
async def test_get_snapshots_partial_cache_hit_with_unknown_ticker(
    mocker,
    polygon: PolygonBackend,
    single_ticker_snapshot_response: dict[str, Any],
) -> None:
    """Test partial cache hit where one missed ticker is unknown upstream."""
    tickers = ["SPY", "ONEQ", "DIA", "IWM"]
    spy_snap = TickerSnapshot(
        ticker="SPY", last_trade_price="450.00", todays_change_percent="0.50"
    )
    dia_snap = TickerSnapshot(
        ticker="DIA", last_trade_price="350.00", todays_change_percent="-0.25"
    )
    oneq_snap = TickerSnapshot(
        ticker="ONEQ", last_trade_price="500.00", todays_change_percent="1.20"
    )

    # Mocking cache to return SPY and DIA. ONEQ and IWM are missed.
    mocker.patch.object(
        polygon,
        "get_snapshots_from_cache",
        return_value=[(spy_snap, 300), (dia_snap, 300)],
    )

    # Mocking the fetch_ticker_snapshot method. Returns a response for ONEQ and IWM;
    # extract_snapshot_if_valid below yields no snapshot for IWM.
    fetch_mock = mocker.patch.object(
        polygon,
        "fetch_ticker_snapshot",
        side_effect=[single_ticker_snapshot_response, single_ticker_snapshot_response],
    )

    # Patch extract_snapshot_if_valid to map payloads -> snapshots/None.
    mocker.patch(
        "merino.providers.suggest.finance.backends.polygon.backend.extract_snapshot_if_valid",
        side_effect=[oneq_snap, None],  # ONEQ valid, IWM invalid
    )

    # Mock metrics client.
    polygon.metrics_client = MagicMock()
    increment_mock = polygon.metrics_client.increment

    # Call the method being tested.
    result = await polygon.get_snapshots(tickers)

    # Asserts — IWM failed, so 3 results in original order.
    assert [s.ticker for s in result] == ["SPY", "ONEQ", "DIA"]

    increment_mock.assert_any_call("polygon.snapshot.cache.partial_hit")
    increment_mock.assert_any_call("polygon.snapshot.invalid")

    # Only ONEQ and IWM should have been fetched.
    assert fetch_mock.await_count == 2
    assert fetch_mock.await_args_list == [call("ONEQ"), call("IWM")]


@pytest.mark.asyncio
async def test_get_snapshots_raises_on_upstream_failure(
    mocker,
    polygon: PolygonBackend,
) -> None:
    """Test get_snapshots when a snapshot request fails: the PolygonError propagates and
    nothing is written to the cache.
    """
    mocker.patch.object(
        polygon,
        "fetch_ticker_snapshot",
        side_effect=PolygonError(
            PolygonErrorMessages.HTTP_REQUEST_ERROR, operation="snapshot", detail="503"
        ),
    )
    store_mock = mocker.patch.object(polygon, "store_snapshots_in_cache")

    # Mock metrics client.
    polygon.metrics_client = MagicMock()

    with pytest.raises(PolygonError):
        await polygon.get_snapshots(["AAPL"])

    store_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_ticker_image_url_success(polygon: PolygonBackend) -> None:
    """Test get_ticker_image_url returns the logo_url when present in the response."""
    client_mock: AsyncMock = cast(AsyncMock, polygon.http_client)
    ticker = "AAPL"
    image_url = "https://example.com/logo.png"

    # Mock metrics client.
    polygon.metrics_client = MagicMock()

    client_mock.get.return_value = Response(
        status_code=200,
        content=orjson.dumps({"results": {"branding": {"logo_url": image_url}}}),
        request=Request(method="GET", url="mock-url"),
    )

    result = await polygon.get_ticker_image_url(ticker)
    assert result == image_url


@pytest.mark.asyncio
async def test_get_ticker_image_url_missing_logo_url(polygon: PolygonBackend) -> None:
    """Test get_ticker_image_url returns None when logo_url is missing from response."""
    client_mock: AsyncMock = cast(AsyncMock, polygon.http_client)
    ticker = "AAPL"

    client_mock.get.return_value = Response(
        status_code=200,
        content=orjson.dumps(
            {
                "results": {
                    "branding": {
                        # no "logo_url"
                    }
                }
            }
        ),
        request=Request(method="GET", url="mock-url"),
    )

    result = await polygon.get_ticker_image_url(ticker)
    assert result is None


@pytest.mark.asyncio
async def test_get_ticker_image_url_http_error(polygon: PolygonBackend):
    """Test get_ticker_image_url returns None and logs error on HTTP failure."""
    client_mock: AsyncMock = cast(AsyncMock, polygon.http_client)
    ticker = "AAPL"

    # Simulate a failed response
    response = Response(
        status_code=500,
        content=b"{}",
        request=Request("GET", f"https://api.polygon.io/v3/reference/tickers/{ticker}"),
    )

    client_mock.get.side_effect = HTTPStatusError(
        "Server Error", request=response.request, response=response
    )

    result = await polygon.get_ticker_image_url(ticker)
    assert result is None


@pytest.mark.asyncio
async def test_get_ticker_image_url_invalid_response_structure(
    polygon: PolygonBackend,
) -> None:
    """Test get_ticker_image_url returns None when branding or results keys are missing."""
    client_mock: AsyncMock = cast(AsyncMock, polygon.http_client)
    ticker = "AAPL"

    client_mock.get.return_value = Response(
        status_code=200,
        content=orjson.dumps({"unexpected": {"data": "bad format"}}),
        request=Request(method="GET", url="mock-url"),
    )

    result = await polygon.get_ticker_image_url(ticker)
    assert result is None


@pytest.mark.asyncio
async def test_download_ticker_image_success(polygon: PolygonBackend, mocker):
    """Test download_ticker_image returns Image object on valid download."""
    image_url = "https://example.com/logo.png"
    image_content = b"\x89PNG\r\n\x1a\n..."

    mocker.patch.object(polygon, "get_ticker_image_url", return_value=image_url)

    mock_response = Response(
        status_code=200,
        content=image_content,
        headers={"Content-Type": "image/png"},
        request=Request(method="GET", url=image_url),
    )

    client_mock = cast(AsyncMock, polygon.http_client)
    client_mock.get.return_value = mock_response

    image = await polygon.download_ticker_image("AAPL")

    assert isinstance(image, Image)
    assert image.content == image_content
    assert image.content_type == "image/png"


@pytest.mark.asyncio
async def test_download_ticker_image_returns_none_if_no_image_url(polygon: PolygonBackend, mocker):
    """Test download_ticker_image returns None if get_ticker_image_url returns None."""
    mocker.patch.object(polygon, "get_ticker_image_url", return_value=None)

    result = await polygon.download_ticker_image("AAPL")
    assert result is None


@pytest.mark.asyncio
async def test_download_ticker_image_failure(polygon: PolygonBackend, mocker):
    """Test download_ticker_image returns None if image download fails."""
    image_url = "https://example.com/logo.png"
    mocker.patch.object(polygon, "get_ticker_image_url", return_value=image_url)

    response = Response(
        status_code=500,
        content=b"server error",
        request=Request("GET", image_url),
    )

    client_mock = cast(AsyncMock, polygon.http_client)
    client_mock.get.side_effect = HTTPStatusError(
        "Image download failed", request=response.request, response=response
    )

    result = await polygon.download_ticker_image("AAPL")

    assert result is None


@pytest.mark.asyncio
async def test_download_ticker_image_with_missing_content_type(polygon: PolygonBackend, mocker):
    """Test download_ticker_image returns 'image/unknown' if Content-Type is missing."""
    image_url = "https://example.com/logo.png"
    image_content = b"some-binary-content"

    mocker.patch.object(polygon, "get_ticker_image_url", return_value=image_url)

    mock_response = Response(
        status_code=200,
        content=image_content,
        headers={},  # No Content-Type
        request=Request(method="GET", url=image_url),
    )

    client_mock = cast(AsyncMock, polygon.http_client)
    client_mock.get.return_value = mock_response

    image = await polygon.download_ticker_image("AAPL")

    assert isinstance(image, Image)
    assert image.content == image_content
    assert image.content_type == "image/svg+xml"


@pytest.mark.asyncio
async def test_upload_ticker_images_skips_none_image_and_uploads_other(
    polygon: PolygonBackend, sample_image, mock_gcs_uploader, mocker
):
    """Test that `bulk_download_and_upload_ticker_images` skips a ticker when its image is None"""
    ticker_skipped = "AAPL"
    ticker_uploaded = "GOOGL"

    # AAPL returns None, GOOGL returns an image
    polygon_mock_download = mocker.patch.object(
        polygon, "download_ticker_image", side_effect=[None, sample_image]
    )

    content_hash = hashlib.sha256(sample_image.content).hexdigest()
    content_len = len(sample_image.content)
    destination_name = f"polygon/{content_hash}_{content_len}.png"
    expected_url = f"https://cdn.example.com/{destination_name}"

    upload_image_mock = mocker.patch.object(
        mock_gcs_uploader, "upload_image", return_value=expected_url
    )

    result = await polygon.bulk_download_and_upload_ticker_images(
        [ticker_skipped, ticker_uploaded],
    )

    assert result == {ticker_uploaded: expected_url}
    assert polygon_mock_download.call_count == 2
    polygon_mock_download.assert_any_await(ticker_skipped)
    polygon_mock_download.assert_any_await(ticker_uploaded)

    assert upload_image_mock.called


@pytest.mark.asyncio
async def test_upload_ticker_images_uploads_if_not_exists(
    polygon: PolygonBackend,
    sample_image: Image,
    mock_gcs_uploader: GcsUploader,
    mocker,
):
    """Test that `bulk_download_and_upload_ticker_images` uploads an image when it does not already exist in GCS."""
    mocker.patch.object(polygon, "download_ticker_image", return_value=sample_image)

    content_hash = hashlib.sha256(sample_image.content).hexdigest()
    content_len = len(sample_image.content)
    destination = f"polygon/{content_hash}_{content_len}.png"
    expected_url = f"https://cdn.example.com/{destination}"

    upload_image_mock = mocker.patch.object(
        mock_gcs_uploader, "upload_image", return_value=expected_url
    )

    result = await polygon.bulk_download_and_upload_ticker_images(["AAPL"])

    assert result == {"AAPL": expected_url}
    assert upload_image_mock.called


@pytest.mark.asyncio
async def test_upload_ticker_images_upload_fails(
    polygon: PolygonBackend,
    sample_image: Image,
    mock_gcs_uploader: GcsUploader,
    mocker,
):
    """Test that `bulk_download_and_upload_ticker_images` skips the ticker if upload_image raises an exception."""
    mocker.patch.object(polygon, "download_ticker_image", return_value=sample_image)
    upload_image_mock = mocker.patch.object(
        mock_gcs_uploader, "upload_image", side_effect=RuntimeError("upload failed")
    )

    result = await polygon.bulk_download_and_upload_ticker_images(["AAPL"])

    assert result == {}
    assert upload_image_mock.called


@pytest.mark.asyncio
async def test_upload_ticker_images_passes_cache_control_to_uploader(
    polygon: PolygonBackend,
    sample_image: Image,
    mock_gcs_uploader: GcsUploader,
    mocker,
):
    """Test that the uploader receives the configured cache_control string."""
    expected_cache_control = settings.providers.polygon.image_cache_control
    # Lock the config shape: image_cache_control must resolve to a plain string.
    assert isinstance(expected_cache_control, str)

    mocker.patch.object(polygon, "download_ticker_image", return_value=sample_image)
    upload_image_mock = mocker.patch.object(
        mock_gcs_uploader, "upload_image", return_value="https://cdn.example.com/fake.svg"
    )

    await polygon.bulk_download_and_upload_ticker_images(["AAPL"])

    assert upload_image_mock.call_count == 1
    for upload_call in upload_image_mock.call_args_list:
        assert upload_call.kwargs["cache_control"] == expected_cache_control


def test_build_finance_manifest_valid():
    """Test that build_finance_manifest creates a valid FinanceManifest with uppercased tickers
    and valid URLs
    """
    input_data = {
        "aapl": "https://cdn.example.com/aapl.png",
        "googl": "https://cdn.example.com/googl.png",
    }

    manifest = PolygonBackend.build_finance_manifest(input_data)

    assert isinstance(manifest, FinanceManifest)
    assert set(manifest.tickers.keys()) == {"AAPL", "GOOGL"}
    assert manifest.tickers["AAPL"] == HttpUrl("https://cdn.example.com/aapl.png")


def test_build_finance_manifest_already_uppercase():
    """Test that build_finance_manifest preserves uppercase tickers correctly."""
    input_data = {
        "AAPL": "https://cdn.example.com/aapl.png",
        "MSFT": "https://cdn.example.com/msft.png",
    }

    manifest = PolygonBackend.build_finance_manifest(input_data)

    assert "AAPL" in manifest.tickers
    assert "MSFT" in manifest.tickers
    assert len(manifest.tickers) == 2


def test_build_finance_manifest_empty_dict():
    """Test that build_finance_manifest works with empty input."""
    manifest = PolygonBackend.build_finance_manifest({})

    assert isinstance(manifest, FinanceManifest)
    assert manifest.tickers == {}


def test_build_finance_manifest_invalid_url_logs_and_returns_empty(caplog):
    """Test that build_finance_manifest returns an empty manifest and logs validation error
    when the input contains an invalid URL.
    """
    input_data = {"AAPL": "not-a-valid-url"}

    caplog.set_level(logging.ERROR)

    manifest = PolygonBackend.build_finance_manifest(input_data)

    assert isinstance(manifest, FinanceManifest)
    assert manifest.tickers == {}

    assert any("Failed to build FinanceManifest" in record.message for record in caplog.records)


@pytest.mark.asyncio
async def test_fetch_manifest_data_success(polygon: PolygonBackend, mocker):
    """Test that fetch_manifest_data returns SUCCESS and a valid FinanceManifest
    when the filemanager returns a valid result.
    """
    mock_manifest = FinanceManifest(tickers={"AAPL": "https://cdn.example.com/aapl.png"})

    mocker.patch.object(
        polygon.filemanager,
        "get_file",
        new_callable=AsyncMock,
        return_value=(GetManifestResultCode.SUCCESS, mock_manifest),
    )

    result_code, manifest = await polygon.fetch_manifest_data()

    assert result_code == GetManifestResultCode.SUCCESS
    assert isinstance(manifest, FinanceManifest)
    assert "AAPL" in manifest.tickers


@pytest.mark.asyncio
async def test_fetch_manifest_data_fail(polygon: PolygonBackend, mocker):
    """Test that fetch_manifest_data returns FAIL and None if filemanager fails to load the manifest."""
    mocker.patch.object(
        polygon.filemanager,
        "get_file",
        new_callable=AsyncMock,
        return_value=(GetManifestResultCode.FAIL, None),
    )

    result_code, manifest = await polygon.fetch_manifest_data()

    assert result_code == GetManifestResultCode.FAIL
    assert manifest is None


@pytest.mark.asyncio
async def test_build_and_upload_manifest_file_success(polygon: PolygonBackend, mocker):
    """Test that build_and_upload_manifest_file uploads the manifest successfully."""
    polygon_upload_mock = mocker.patch.object(
        polygon,
        "bulk_download_and_upload_ticker_images",
        return_value={"AAPL": "https://cdn.example.com/aapl.png"},
    )

    upload_content_mock = mocker.patch.object(
        polygon.gcs_uploader, "upload_content", return_value=MagicMock()
    )

    await polygon.build_and_upload_manifest_file()

    assert polygon_upload_mock.awaited
    assert upload_content_mock.called


@pytest.mark.asyncio
async def test_build_and_upload_manifest_file_upload_fails(
    polygon: PolygonBackend, mocker, caplog
):
    """Test that build_and_upload_manifest_file logs an error if manifest upload fails."""
    caplog.set_level("ERROR")

    mocker.patch.object(
        polygon,
        "bulk_download_and_upload_ticker_images",
        return_value={"AAPL": "https://cdn.example.com/aapl.png"},
    )

    upload_content_mock = mocker.patch.object(
        polygon.gcs_uploader, "upload_content", return_value=None
    )

    await polygon.build_and_upload_manifest_file()

    assert upload_content_mock.called
    assert "polygon manifest upload failed" in caplog.text
