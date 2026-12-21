# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""Unit tests for the Framed Widgets backend."""

import asyncio
import freezegun
import hashlib
import json
import pytest
import logging

import semver

from pathlib import Path

from gcloud.aio.storage import Storage
from pydantic import HttpUrl
from pytest import LogCaptureFixture
from typing import Any, Generator
from unittest.mock import AsyncMock, MagicMock, call, patch

from merino.providers.widgets.iframed.backends.framed import (
    _ASYNC_TASK_NAME_PREFIX,
    _ASYNC_TASK_NAME_SUFFIX,
    FramedWidgetsBackend,
)
from merino.providers.widgets.iframed.backends.protocol import (
    FramedWidgetGCS,
    FramedWidgetResponse,
)

SHA256SUMS_FIXTURE_PATH = Path("apps/merino/tests/data/widgets/framed/SHA256SUMS")

# fake SHA hashes used to mock contents of a SHA256SUMS file
SHA_HASH_A = "a" * 64
SHA_HASH_B = "b" * 64


def build_wiz_json(
    state: str = "SUCCESS",
    verdict: str = "PASSED_BY_POLICY",
    malware_count: int = 0,
    files_scanned_count: int = 19,
) -> dict[str, Any]:
    """Return a minimal Wiz scan output containing the fields checked by check_wiz_scan.

    Defaults to a passing scan.
    """
    return {
        "status": {"state": state, "verdict": verdict},
        "result": {
            "analytics": {
                "filesScannedCount": files_scanned_count,
                "malware": {"totalCount": malware_count},
            }
        },
    }


WIDGET_MANIFEST = [
    FramedWidgetGCS(
        bucket_name="test bucket 1",
        quarantine_bucket_name="test quarantine bucket 1",
        cdn_host="https://test-bucket-1",
        enabled=True,
        id="test1",
        vendor="mozilla",
    ),
    FramedWidgetGCS(
        bucket_name="test bucket 2",
        quarantine_bucket_name="",
        cdn_host="https://test-bucket-2",
        enabled=True,
        id="test2",
        vendor="mozilla",
    ),
]


@pytest.fixture(name="gcs_client_mock")
def fixture_gcs_client_mock() -> Storage:
    """Return a mock GCS Storage client."""
    return MagicMock(spec=Storage)


@pytest.fixture(name="backend")
def fixture_backend(
    gcs_client_mock: Storage,
    statsd_mock,
) -> FramedWidgetsBackend:
    """Return a FramedBackend instance for testing."""
    return FramedWidgetsBackend(gcs_client=gcs_client_mock, metrics_client=statsd_mock)


def make_widget(id: str, version: str) -> FramedWidgetResponse:
    """Build a FramedWidgetResponse for the given widget id and version."""
    return FramedWidgetResponse(
        enabled=True,
        id=id,
        vendor="mozilla",
        url=HttpUrl(f"https://cdn.example.com/{id}/{version}/index.html"),
    )


class TestFetch:
    """Test the entry point fetch function."""

    @pytest.mark.asyncio
    async def test_returns_widgets(self, backend: FramedWidgetsBackend) -> None:
        """Test the happy path."""
        backend.widgets_manifest = WIDGET_MANIFEST

        with patch.object(
            backend, "_build_widget_response", new=AsyncMock()
        ) as mock_build_response:
            mock_build_response.return_value = FramedWidgetResponse(
                enabled=True, id="test", vendor="mozilla", url=HttpUrl("https://mozilla.org")
            )

            result = await backend.fetch()

            # we should have a FramedWidgetResponse for each widget in the manifest
            assert len(result) == len(WIDGET_MANIFEST)

            for res in result:
                assert isinstance(res, FramedWidgetResponse)

    @pytest.mark.asyncio
    async def test_skips_widgets_when_gcs_lookup_fails(
        self, backend: FramedWidgetsBackend
    ) -> None:
        """Test fetch."""
        backend.widgets_manifest = WIDGET_MANIFEST

        with patch.object(
            backend, "_build_widget_response", new=AsyncMock()
        ) as mock_build_response:
            mock_build_response.side_effect = [
                FramedWidgetResponse(
                    enabled=True, id="test", vendor="mozilla", url=HttpUrl("https://mozilla.org")
                ),
                None,
            ]

            result = await backend.fetch()

            # we should have a FramedWidgetResponse for each widget in the manifest that doesn't error
            assert len(result) == len(WIDGET_MANIFEST) - 1

            for res in result:
                assert isinstance(res, FramedWidgetResponse)

    @pytest.mark.asyncio
    async def test_falls_back_to_cached_widget_when_lookup_fails(
        self, backend: FramedWidgetsBackend, statsd_mock, caplog: LogCaptureFixture
    ) -> None:
        """A failed lookup should return the previously fetched version of that widget."""
        backend.widgets_manifest = WIDGET_MANIFEST

        cached_widgets = {
            "test1": make_widget("test1", "1.0.0"),
            "test2": make_widget("test2", "1.0.0"),
        }
        fresh_widgets = {"test1": make_widget("test1", "2.0.0"), "test2": None}

        with patch.object(backend, "_build_widget_response", new=AsyncMock()) as mock_build:
            # first fetch succeeds for every widget and populates the cache
            mock_build.side_effect = lambda widget: cached_widgets[widget.id]

            assert await backend.fetch() == [cached_widgets["test1"], cached_widgets["test2"]]

            # second fetch: widget with id test1 has a new release, test2's lookup fails
            mock_build.side_effect = lambda widget: fresh_widgets[widget.id]

            caplog.set_level(logging.WARNING)

            result = await backend.fetch()

        # widget id test1 is fresh, test2 falls back to the cached 1.0.0, manifest order is kept
        assert result == [fresh_widgets["test1"], cached_widgets["test2"]]
        assert backend.cached_widgets["test1"] == fresh_widgets["test1"]

        # the fallback is logged and counted
        stale_logs = [r for r in caplog.records if "cached version" in r.message]

        assert len(stale_logs) == 1
        assert stale_logs[0].__dict__["id"] == "test2"

        statsd_mock.increment.assert_called_once_with(
            "providers.widgets.framed.stale", tags={"widget": "test2"}
        )

    @pytest.mark.asyncio
    async def test_falls_back_to_cached_widget_when_task_is_cancelled(
        self, backend: FramedWidgetsBackend, statsd_mock
    ) -> None:
        """A cancelled (timed out) task should return the cached version of the widget."""
        backend.widgets_manifest = WIDGET_MANIFEST

        cached = make_widget("test2", "1.0.0")

        backend.cached_widgets["test2"] = cached

        async def build(widget: FramedWidgetGCS) -> FramedWidgetResponse:
            if widget.id == "test2":
                # simulate the task being cancelled by the task runner's timeout
                raise asyncio.CancelledError

            return make_widget(widget.id, "2.0.0")

        # patch the _build_widget_response function to force a timeout for widget id test2
        with patch.object(backend, "_build_widget_response", new=build):
            result = await backend.fetch()

        assert result == [make_widget("test1", "2.0.0"), cached]

        statsd_mock.increment.assert_called_once_with(
            "providers.widgets.framed.stale", tags={"widget": "test2"}
        )


class TestBuildWidgetResponseMetricsTimeoutHandler:
    """Test the metrics_timeout_handler function."""

    def test_metrics_timeout_handler(self, backend: FramedWidgetsBackend, statsd_mock):
        """Test that the handler calls metrics with the expected values."""
        task = MagicMock(spec=asyncio.Task)
        task.get_name.return_value = f"{_ASYNC_TASK_NAME_PREFIX}test2"
        backend.build_widget_response_metrics_timeout_handler([task])
        statsd_mock.increment.assert_called_once_with(
            "providers.widgets.framed.query.timeout", tags={"widget": "test2"}
        )


class TestDownloadFileMetricsTimeoutHandler:
    """Test the download_file_metrics_timeout_handler function."""

    def test_download_file_metrics_timeout_handler(
        self, backend: FramedWidgetsBackend, statsd_mock
    ) -> None:
        """Verify only the widget id is tagged, even if the file path contains the suffix."""
        task = MagicMock(spec=asyncio.Task)
        task.get_name.return_value = (
            f"{_ASYNC_TASK_NAME_PREFIX}test1{_ASYNC_TASK_NAME_SUFFIX}1.0.0/a#b.js"
        )

        backend.download_file_metrics_timeout_handler([task])

        statsd_mock.increment.assert_called_once_with(
            "providers.widgets.framed.download.timeout", tags={"widget": "test1"}
        )


class TestUploadFileMetricsTimeoutHandler:
    """Test the upload_file_metrics_timeout_handler function."""

    def test_upload_file_metrics_timeout_handler(
        self, backend: FramedWidgetsBackend, statsd_mock
    ) -> None:
        """Verify only the widget id is tagged, even if the file path contains the suffix."""
        task = MagicMock(spec=asyncio.Task)
        task.get_name.return_value = (
            f"{_ASYNC_TASK_NAME_PREFIX}test1{_ASYNC_TASK_NAME_SUFFIX}/local/dir/1.0.0/a#b.js"
        )

        backend.upload_file_metrics_timeout_handler([task])

        statsd_mock.increment.assert_called_once_with(
            "providers.widgets.framed.upload.timeout", tags={"widget": "test1"}
        )


class TestBuildWidgetResponse:
    """Test the _build_widget_response function."""

    @pytest.mark.asyncio
    async def test_returns_expected_response(self, backend: FramedWidgetsBackend):
        """Verify a FramedWidgetResponse is returned."""
        widget = WIDGET_MANIFEST[0]
        mocked_url = HttpUrl("https://mozilla.org")

        expected = FramedWidgetResponse(
            enabled=widget.enabled, id=widget.id, vendor=widget.vendor, url=mocked_url
        )

        with (
            patch.object(
                backend, "_get_latest_semver_from_gcs", new=AsyncMock()
            ) as mock_get_semver,
            patch.object(FramedWidgetsBackend, "build_public_url") as mock_build_url,
        ):
            mock_get_semver.return_value = "1.0.test"
            mock_build_url.return_value = mocked_url

            result = await backend._build_widget_response(widget)

            assert isinstance(result, FramedWidgetResponse)

            mock_build_url.assert_called_once()

            assert result == expected

    @pytest.mark.asyncio
    async def test_returns_none_when_fails_to_get_semver(
        self, backend: FramedWidgetsBackend, caplog: LogCaptureFixture, filter_caplog: Any
    ):
        """Verify None is returned when the call to get the latest semver raises"""
        caplog.set_level(logging.WARNING)

        with (
            patch.object(
                backend, "_get_latest_semver_from_gcs", new=AsyncMock()
            ) as mock_get_release,
            patch.object(FramedWidgetsBackend, "build_public_url") as mock_build_url,
        ):
            mock_get_release.side_effect = Exception("GCS call raised")

            result = await backend._build_widget_response(WIDGET_MANIFEST[0])

            assert result is None

            mock_build_url.assert_not_called()

            # get error records
            error_records = filter_caplog(
                caplog.records,
                "merino.providers.widgets.iframed.backends.framed",
            )

            # verify expected error was logged
            assert len(error_records) == 1
            assert "Error retrieving latest semver for framed widget" == error_records[0].message

    @pytest.mark.asyncio
    async def test_returns_none_when_building_url_raises(
        self, backend: FramedWidgetsBackend, caplog: LogCaptureFixture, filter_caplog: Any
    ):
        """Verify None is returned when the call to get the latest semver raises"""
        caplog.set_level(logging.WARNING)

        with (
            patch.object(
                backend, "_get_latest_semver_from_gcs", new=AsyncMock()
            ) as mock_get_release,
            patch.object(FramedWidgetsBackend, "build_public_url") as mock_build_url,
        ):
            mock_get_release.return_value = "1.0.test"
            mock_build_url.side_effect = ValueError("error!")

            result = await backend._build_widget_response(WIDGET_MANIFEST[0])

            assert result is None

            mock_get_release.assert_awaited_once()
            mock_build_url.assert_called_once()

            # get error records
            error_records = filter_caplog(
                caplog.records,
                "merino.providers.widgets.iframed.backends.framed",
            )

            # verify expected error was logged
            assert len(error_records) == 1
            assert "Error retrieving latest semver for framed widget" == error_records[0].message


class TestGetLatestSemverFromGcs:
    """Test the _get_latest_semver_from_gcs function."""

    @pytest.mark.asyncio
    async def test_returns_highest_semver(self, backend: FramedWidgetsBackend) -> None:
        """Test the happy path."""
        with (
            patch.object(backend, "_get_bucket_folders", new=AsyncMock()) as mock_get_folders,
            patch.object(FramedWidgetsBackend, "get_highest_semver") as mock_get_highest_semver,
        ):
            mock_get_highest_semver.return_value = "1.6.2"

            result = await backend._get_latest_semver_from_gcs("bucket-name-doesnt-matter")

            assert result == "1.6.2"
            mock_get_folders.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_raises_when_no_semver_found(self, backend: FramedWidgetsBackend) -> None:
        """Test the function raises when no semver was found."""
        with (
            patch.object(backend, "_get_bucket_folders", new=AsyncMock()) as mock_get_folders,
            patch.object(FramedWidgetsBackend, "get_highest_semver") as mock_get_highest_semver,
        ):
            mock_get_highest_semver.return_value = None

            with pytest.raises(ValueError):
                await backend._get_latest_semver_from_gcs("bucket-name-doesnt-matter")

            mock_get_folders.assert_awaited_once()


class TestBuildPublicUrl:
    """Test the static build_public_url helper."""

    def test_build_url(self, backend: FramedWidgetsBackend):
        """Verify the URL is built as expected."""
        result = backend.build_public_url(
            cdn_host="stage-widgets-test.merino.nonprod.webservices.mozgcp.net", semver="1.0.test"
        )

        assert result == HttpUrl(
            "https://stage-widgets-test.merino.nonprod.webservices.mozgcp.net/1.0.test/index.html"
        )


class TestGetHighestSemver:
    """Test the static filter_and_sort_semvers function."""

    def test_happy_path(self, backend: FramedWidgetsBackend) -> None:
        """Test that strings are filtered and sorted as expected."""
        valid_releases = {"1.6.2/", "1.0.20261030214548/", "1.4.0/", "1.3.20261112182920/"}

        random_folders = {"tmp/", "bak/", "7thelastthingirememberwas/", "1.0.1.0.1.0/"}

        assert backend.get_highest_semver(valid_releases.union(random_folders)) == "1.6.2"

    def test_no_valid_semvers(self, backend: FramedWidgetsBackend) -> None:
        """Test that no valid semver strings results in a None response."""
        random_folders = {"tmp/", "bak/", "7thelastthingirememberwas/", "1.0.1.0.1.0/"}

        assert backend.get_highest_semver(random_folders) is None

    def test_filters_out_prereleases_and_builds(self, backend: FramedWidgetsBackend) -> None:
        """Test that pre-release and build versions are skipped."""
        valid_releases = {
            "1.6.2/",
            "1.0.20261030214548/",
            "3.4.5-pre.2+build.4/",
            "2.4.5+build.5/",
            "2.3.5-0.1.2/",
            "1.3.20261112182920/",
        }

        assert backend.get_highest_semver(valid_releases) == "1.6.2"

    def test_only_prereleases_and_builds(self, backend: FramedWidgetsBackend) -> None:
        """Test that None is returned when only pre-release and build versions were found."""
        valid_releases = {"3.4.5-pre.2+build.4/", "2.4.5+build.5/", "2.3.5-0.1.2/"}

        assert backend.get_highest_semver(valid_releases) is None


class TestDownloadBlob:
    """Test the _download_blob function."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "blob_name",
        ["1.0.0/../../haxx.html", "../haxx.html", "/etc/passwd"],
        ids=["nested_traversal", "root_traversal", "absolute_path"],
    )
    async def test_raises_when_path_escapes_tmp_dir(
        self, backend: FramedWidgetsBackend, tmp_path: Path, blob_name: str
    ) -> None:
        """Verify blob names resolving outside tmp_dir raise and are never downloaded."""
        gcs_client = MagicMock()
        gcs_client.download_to_filename = AsyncMock()

        with patch.object(backend, "gcs_client", gcs_client):
            with pytest.raises(ValueError, match="Invalid local path"):
                await backend._download_blob(
                    bucket_name="test quarantine bucket 1",
                    blob_name=blob_name,
                    tmp_dir=str(tmp_path),
                )

        gcs_client.download_to_filename.assert_not_called()


class TestDownloadReleaseFiles:
    """Test the _download_release_files function."""

    FILES = ["1.0.0/SHA256SUMS", "1.0.0/index.html"]

    @pytest.mark.asyncio
    async def test_downloads_all_files(
        self, backend: FramedWidgetsBackend, tmp_path: Path
    ) -> None:
        """Verify every file is downloaded from the quarantine bucket."""

        async def fake_download(bucket_name: str, blob_name: str, tmp_dir: str) -> str:
            return f"{tmp_dir}/{blob_name}"

        with patch.object(backend, "_download_blob", side_effect=fake_download) as download:
            result = await backend._download_release_files(
                widget=WIDGET_MANIFEST[0], release="1.0.0", files=self.FILES, tmp_dir=str(tmp_path)
            )

        # should return all the files at a local path
        assert result == list(map(lambda file: f"{str(tmp_path)}/{file}", self.FILES))
        assert download.call_count == 2
        assert all(
            c.kwargs["bucket_name"] == "test quarantine bucket 1" for c in download.call_args_list
        )

    @pytest.mark.asyncio
    async def test_error_when_download_times_out(
        self, backend: FramedWidgetsBackend, tmp_path: Path, statsd_mock, caplog: LogCaptureFixture
    ) -> None:
        """A download exceeding the timeout should fail the release and record a metric."""
        caplog.set_level(logging.INFO)

        # make sure SHA256SUMS succeeds, but index.html exceeds the patched timeout value (which is 0.01 below)
        async def slow_download(bucket_name: str, blob_name: str, tmp_dir: str) -> str:
            if blob_name.endswith("index.html"):
                # don't love sleep-based test conditions, but...
                await asyncio.sleep(1)

            return f"{tmp_dir}/{blob_name}"

        with (
            patch(
                "merino.providers.widgets.iframed.backends.framed._download_release_timeout", 0.01
            ),
            patch.object(backend, "_download_blob", new=slow_download),
        ):
            result = await backend._download_release_files(
                widget=WIDGET_MANIFEST[0], release="1.0.0", files=self.FILES, tmp_dir=str(tmp_path)
            )

        assert result is None
        statsd_mock.increment.assert_called_once_with(
            "providers.widgets.framed.download.timeout", tags={"widget": "test1"}
        )
        assert_download_failure_logged(caplog, file="1.0.0/index.html", error="timed out")

    @pytest.mark.asyncio
    async def test_error_when_download_raises(
        self, backend: FramedWidgetsBackend, tmp_path: Path, caplog: LogCaptureFixture
    ) -> None:
        """A download raising an exception should fail the release without crashing."""
        caplog.set_level(logging.INFO)

        # make sure the index.html file download fails, but the SHA256SUMS file succeeds
        async def failing_download(bucket_name: str, blob_name: str, tmp_dir: str) -> str:
            if blob_name.endswith("index.html"):
                raise Exception("oh no!")

            return f"{tmp_dir}/{blob_name}"

        with patch.object(backend, "_download_blob", new=failing_download):
            result = await backend._download_release_files(
                widget=WIDGET_MANIFEST[0], release="1.0.0", files=self.FILES, tmp_dir=str(tmp_path)
            )

        assert result is None
        assert_download_failure_logged(caplog, file="1.0.0/index.html", error="oh no!")


FRAMED_MODULE = "merino.providers.widgets.iframed.backends.framed"


def assert_download_failure_logged(caplog: LogCaptureFixture, file: str, error: str) -> None:
    """Assert a single info-level log names the file that failed to download, and why."""
    records = [
        r for r in caplog.records if r.message == "Framed widget release file failed to download"
    ]

    assert len(records) == 1
    assert records[0].levelname == "INFO"
    assert records[0].__dict__["file"] == file
    assert records[0].__dict__["error"] == error


@pytest.fixture(name="sentry")
def fixture_sentry() -> Generator[MagicMock, None, None]:
    """Patch Sentry's capture functions in the framed backend module."""
    with (
        patch(f"{FRAMED_MODULE}.sentry_sdk.capture_exception") as capture_exception,
        patch(f"{FRAMED_MODULE}.sentry_sdk.capture_message") as capture_message,
    ):
        yield MagicMock(capture_exception=capture_exception, capture_message=capture_message)


def assert_single_sentry_event(sentry: MagicMock, caplog: LogCaptureFixture) -> None:
    """Assert a failure sent exactly one Sentry event.

    Error-level logs are sent to Sentry by its logging integration, so there must be none,
    or the failure would be reported twice.
    """
    assert sentry.capture_exception.call_count + sentry.capture_message.call_count == 1
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


class TestPromoteWidgets:
    """Test the promote_widgets function."""

    @pytest.fixture(name="manifest")
    def fixture_manifest(self) -> list[FramedWidgetGCS]:
        """Return a manifest with two quarantined widgets and one without a quarantine bucket."""
        return [
            WIDGET_MANIFEST[0],
            WIDGET_MANIFEST[1],
            WIDGET_MANIFEST[0].model_copy(
                update={"id": "test3", "quarantine_bucket_name": "test quarantine bucket 3"}
            ),
        ]

    @pytest.mark.asyncio
    async def test_processes_each_quarantined_widget(
        self, backend: FramedWidgetsBackend, manifest: list[FramedWidgetGCS]
    ) -> None:
        """Verify each widget with a quarantine bucket has its latest release processed."""
        backend.widgets_manifest = manifest

        with (
            patch.object(
                backend,
                "_get_latest_semver_from_gcs",
                new=AsyncMock(side_effect=["1.0.0", "2.0.0"]),
            ) as get_latest,
            patch.object(
                backend, "_process_release", new=AsyncMock(side_effect=["skipped", "error"])
            ) as process,
        ):
            result = await backend.promote_widgets()

        # test2 has no quarantine bucket, so it is skipped
        assert result == {"test1": "skipped", "test3": "error"}
        assert [c.kwargs["bucket_name"] for c in get_latest.await_args_list] == [
            "test quarantine bucket 1",
            "test quarantine bucket 3",
        ]
        assert [(c.args[0].id, c.args[1]) for c in process.await_args_list] == [
            ("test1", "1.0.0"),
            ("test3", "2.0.0"),
        ]

    @pytest.mark.asyncio
    async def test_returns_skipped_when_quarantine_bucket_empty(
        self,
        backend: FramedWidgetsBackend,
        manifest: list[FramedWidgetGCS],
        sentry: MagicMock,
        caplog: LogCaptureFixture,
    ) -> None:
        """Verify an empty quarantine bucket returns 'skipped'."""
        backend.widgets_manifest = manifest
        caplog.set_level(logging.INFO)
        error = ValueError("No release folders found.")

        with (
            patch.object(
                backend, "_get_latest_semver_from_gcs", new=AsyncMock(side_effect=[error, "2.0.0"])
            ),
            patch.object(
                backend, "_process_release", new=AsyncMock(return_value="promoted")
            ) as process,
        ):
            result = await backend.promote_widgets()

        assert result == {"test1": "skipped", "test3": "promoted"}

        # process should only be called for test3, as test1 raises before getting to that point
        process.assert_awaited_once()

        sentry.capture_exception.assert_not_called()
        sentry.capture_message.assert_not_called()

        records = [r for r in caplog.records if r.message == "Quarantine bucket has no releases"]

        assert len(records) == 1
        assert records[0].__dict__["id"] == "test1"
        assert records[0].__dict__["bucket"] == "test quarantine bucket 1"

    @pytest.mark.asyncio
    async def test_error_when_release_lookup_fails(
        self,
        backend: FramedWidgetsBackend,
        manifest: list[FramedWidgetGCS],
        sentry: MagicMock,
        caplog: LogCaptureFixture,
    ) -> None:
        """Verify returns 'error' when a GCS failure occurs."""
        backend.widgets_manifest = manifest
        caplog.set_level(logging.INFO)
        error = RuntimeError("GCS failure")

        with (
            patch.object(
                backend, "_get_latest_semver_from_gcs", new=AsyncMock(side_effect=[error, "2.0.0"])
            ),
            patch.object(
                backend, "_process_release", new=AsyncMock(return_value="skipped")
            ) as process,
        ):
            result = await backend.promote_widgets()

        assert result == {"test1": "error", "test3": "skipped"}

        # process should only be called for test3, as test1 raises before getting to that point
        process.assert_awaited_once()

        sentry.capture_exception.assert_called_once_with(error)
        assert_single_sentry_event(sentry, caplog)

        records = [
            r for r in caplog.records if r.message == "Error promoting framed widget release"
        ]
        assert len(records) == 1
        assert records[0].__dict__["id"] == "test1"
        assert records[0].__dict__["bucket"] == "test quarantine bucket 1"

    @pytest.mark.asyncio
    async def test_exception_does_not_stop_other_widgets(
        self,
        backend: FramedWidgetsBackend,
        manifest: list[FramedWidgetGCS],
        sentry: MagicMock,
        caplog: LogCaptureFixture,
    ) -> None:
        """Verify an unexpected exception for one widget is reported and the loop continues."""
        backend.widgets_manifest = manifest
        caplog.set_level(logging.INFO)
        error = RuntimeError("boom")

        with (
            patch.object(
                backend,
                "_get_latest_semver_from_gcs",
                new=AsyncMock(side_effect=["1.0.0", "2.0.0"]),
            ),
            patch.object(
                backend, "_process_release", new=AsyncMock(side_effect=[error, "skipped"])
            ),
        ):
            result = await backend.promote_widgets()

        assert result == {"test1": "error", "test3": "skipped"}
        sentry.capture_exception.assert_called_once_with(error)
        assert_single_sentry_event(sentry, caplog)

        records = [
            r for r in caplog.records if r.message == "Error promoting framed widget release"
        ]
        assert len(records) == 1
        assert records[0].__dict__["release"] == "1.0.0"


class TestProcessRelease:
    """Test the _process_release function."""

    RELEASE = "1.0.0"
    FILES = ["1.0.0/SHA256SUMS", "1.0.0/index.html"]
    CONTENTS = b"<html></html>"
    HIDDEN_FOLDER = "_pre_release_20261208143005"
    REMOTE_FILES = [f"{HIDDEN_FOLDER}/index.html"]

    @pytest.fixture(autouse=True)
    def info_logs(self, caplog: LogCaptureFixture) -> None:
        """Capture info-level logs, so error-level logs can be told apart from them."""
        caplog.set_level(logging.INFO)

    @pytest.fixture(name="sha256sums")
    def fixture_sha256sums(self) -> list[tuple[str, str]]:
        """Return a parsed SHA256SUMS matching FILES and CONTENTS."""
        return [(hashlib.sha256(self.CONTENTS).hexdigest(), "index.html")]

    @pytest.fixture(name="gcs")
    def fixture_gcs(self, backend: FramedWidgetsBackend, sha256sums: list[tuple[str, str]]):
        """Patch the GCS lookups, downloads, and uploads with a release that passes every check.

        Downloads write real files to the temp dir so checksum verification runs for real.
        Set `public_files` or `quarantine_files` on the yielded mock to change bucket listings.
        """
        mocks = MagicMock(public_files=[], quarantine_files=list(self.FILES))

        # return either public facing or quarantine bucket files, depending on which
        # bucket name was given.
        async def fake_list_files(release: str, bucket_name: str) -> list[str]:
            if bucket_name == WIDGET_MANIFEST[0].bucket_name:
                return list(mocks.public_files)
            return list(mocks.quarantine_files)

        async def fake_download(
            widget: FramedWidgetGCS, release: str, files: list[str], tmp_dir: str
        ) -> list[str] | None:
            local_files = []
            for file in files:
                local_path = Path(tmp_dir) / file
                local_path.parent.mkdir(parents=True, exist_ok=True)
                local_path.write_bytes(self.CONTENTS)
                local_files.append(str(local_path))
            return local_files

        with (
            patch.object(
                backend,
                "_get_release_files_from_bucket",
                new=AsyncMock(side_effect=fake_list_files),
            ) as list_files,
            patch.object(
                backend, "_get_sha256sums", new=AsyncMock(return_value=sha256sums)
            ) as get_sha256sums,
            patch.object(
                backend, "_download_release_files", side_effect=fake_download
            ) as download,
            patch.object(backend, "wiz_scan", new=AsyncMock(return_value=True)) as wiz_scan,
            patch.object(
                FramedWidgetsBackend,
                "_create_hidden_folder_name",
                return_value=self.HIDDEN_FOLDER,
            ),
            patch.object(
                backend,
                "_upload_release_to_hidden_folder",
                new=AsyncMock(return_value=list(self.REMOTE_FILES)),
            ) as upload,
            patch.object(
                backend, "_promote_hidden_release_to_semver", new=AsyncMock(return_value=True)
            ) as promote,
        ):
            mocks.list_files = list_files
            mocks.get_sha256sums = get_sha256sums
            mocks.download = download
            mocks.wiz_scan = wiz_scan
            mocks.upload = upload
            mocks.promote = promote
            yield mocks

    async def _process(self, backend: FramedWidgetsBackend) -> str:
        return await backend._process_release(widget=WIDGET_MANIFEST[0], release=self.RELEASE)

    @pytest.mark.asyncio
    async def test_passes_all_checks(
        self, backend: FramedWidgetsBackend, gcs: MagicMock, sentry: MagicMock
    ) -> None:
        """Verify a release passing every check is uploaded and promoted."""
        assert await self._process(backend) == "promoted"

        # public bucket is checked first, then the quarantine bucket
        assert gcs.list_files.await_args_list == [
            call(release="1.0.0", bucket_name="test bucket 1"),
            call(release="1.0.0", bucket_name="test quarantine bucket 1"),
        ]

        gcs.get_sha256sums.assert_awaited_once_with(
            semver="1.0.0", bucket_name="test quarantine bucket 1"
        )

        # SHA256SUMS was already fetched by _get_sha256sums, so it isn't downloaded again
        gcs.download.assert_called_once()
        assert gcs.download.call_args.args[2] == ["1.0.0/index.html"]

        # the scan should target the release folder within the temp download directory
        gcs.wiz_scan.assert_awaited_once()
        assert gcs.wiz_scan.call_args.kwargs["local_directory"].endswith("/1.0.0")
        assert gcs.wiz_scan.call_args.kwargs["widget_id"] == "test1"
        assert gcs.wiz_scan.call_args.kwargs["release"] == "1.0.0"

        # verified files are uploaded to the hidden folder in the public bucket
        gcs.upload.assert_awaited_once()
        upload_kwargs = gcs.upload.call_args.kwargs
        assert upload_kwargs["widget_id"] == "test1"
        assert upload_kwargs["release"] == "1.0.0"
        assert upload_kwargs["hidden_folder"] == self.HIDDEN_FOLDER
        assert upload_kwargs["bucket_name"] == "test bucket 1"
        assert [Path(f).name for f in upload_kwargs["local_files"]] == ["index.html"]

        gcs.promote.assert_awaited_once_with(
            widget_id="test1",
            hidden_folder=self.HIDDEN_FOLDER,
            remote_files=self.REMOTE_FILES,
            release="1.0.0",
            bucket_name="test bucket 1",
        )

        sentry.capture_exception.assert_not_called()
        sentry.capture_message.assert_not_called()

    @pytest.mark.asyncio
    async def test_promotes_when_partially_public(
        self, backend: FramedWidgetsBackend, gcs: MagicMock
    ) -> None:
        """Verify a partially promoted release isn't skipped, and is promoted again."""
        gcs.public_files = ["1.0.0/other.html"]

        assert await self._process(backend) == "promoted"

        gcs.upload.assert_awaited_once()
        gcs.promote.assert_awaited_once()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "files",
        [["1.0.0/index.html"], ["1.0.0/images/SHA256SUMS", "1.0.0/index.html"]],
        ids=["missing", "not_in_release_root"],
    )
    async def test_error_when_sha256sums_missing(
        self,
        backend: FramedWidgetsBackend,
        gcs: MagicMock,
        sentry: MagicMock,
        caplog: LogCaptureFixture,
        files: list[str],
    ) -> None:
        """Verify the release errors early when SHA256SUMS isn't at the release root."""
        gcs.quarantine_files = files

        assert await self._process(backend) == "error"

        gcs.get_sha256sums.assert_not_called()
        gcs.download.assert_not_called()
        assert "missing SHA256SUMS" in sentry.capture_message.call_args.args[0]
        assert_single_sentry_event(sentry, caplog)

    @pytest.mark.asyncio
    async def test_error_when_sha256sums_unreadable(
        self,
        backend: FramedWidgetsBackend,
        gcs: MagicMock,
        sentry: MagicMock,
        caplog: LogCaptureFixture,
    ) -> None:
        """Verify the release errors and reports to Sentry when SHA256SUMS can't be read."""
        error = ValueError("Malformed SHA256SUMS line 1")
        gcs.get_sha256sums.side_effect = error

        assert await self._process(backend) == "error"

        sentry.capture_exception.assert_called_once_with(error)
        assert_single_sentry_event(sentry, caplog)
        gcs.download.assert_not_called()

    @pytest.mark.asyncio
    async def test_error_when_release_incomplete(
        self,
        backend: FramedWidgetsBackend,
        gcs: MagicMock,
        sentry: MagicMock,
        caplog: LogCaptureFixture,
    ) -> None:
        """Verify the release errors when a file listed in SHA256SUMS is missing from GCS."""
        gcs.get_sha256sums.return_value = [
            (SHA_HASH_A, "index.html"),
            (SHA_HASH_B, "missing.js"),
        ]

        assert await self._process(backend) == "error"

        assert "don't match SHA256SUMS" in sentry.capture_message.call_args.args[0]
        assert_single_sentry_event(sentry, caplog)
        gcs.download.assert_not_called()

    @pytest.mark.asyncio
    async def test_error_when_downloads_fail(
        self,
        backend: FramedWidgetsBackend,
        gcs: MagicMock,
        sentry: MagicMock,
        caplog: LogCaptureFixture,
    ) -> None:
        """Verify the release errors, and is reported once, when downloading files fails."""
        gcs.download.side_effect = None
        gcs.download.return_value = None

        assert await self._process(backend) == "error"

        assert "failed to download" in sentry.capture_message.call_args.args[0]
        assert_single_sentry_event(sentry, caplog)
        gcs.wiz_scan.assert_not_called()

    @pytest.mark.asyncio
    async def test_error_when_checksums_mismatch(
        self,
        backend: FramedWidgetsBackend,
        gcs: MagicMock,
        sentry: MagicMock,
        caplog: LogCaptureFixture,
    ) -> None:
        """Verify the release errors, without a Wiz scan, when a file hash doesn't match."""
        gcs.get_sha256sums.return_value = [(SHA_HASH_A, "index.html")]

        assert await self._process(backend) == "error"

        assert "SHA256 verification" in sentry.capture_message.call_args.args[0]
        assert_single_sentry_event(sentry, caplog)
        gcs.wiz_scan.assert_not_called()

    @pytest.mark.asyncio
    async def test_error_when_wiz_scan_fails(
        self, backend: FramedWidgetsBackend, gcs: MagicMock
    ) -> None:
        """Verify the release errors when the Wiz scan fails."""
        gcs.wiz_scan.return_value = False

        assert await self._process(backend) == "error"

        gcs.wiz_scan.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_skipped_when_already_public(
        self, backend: FramedWidgetsBackend, gcs: MagicMock, sentry: MagicMock
    ) -> None:
        """Verify a release already in the public bucket is skipped without further checks."""
        gcs.public_files = ["1.0.0/index.html"]

        assert await self._process(backend) == "skipped"

        assert gcs.list_files.await_args_list == [
            call(release="1.0.0", bucket_name="test bucket 1"),
            call(release="1.0.0", bucket_name="test quarantine bucket 1"),
        ]
        gcs.get_sha256sums.assert_not_called()
        gcs.download.assert_not_called()
        gcs.upload.assert_not_called()
        sentry.capture_message.assert_not_called()

    @pytest.mark.asyncio
    async def test_error_when_upload_fails(
        self, backend: FramedWidgetsBackend, gcs: MagicMock
    ) -> None:
        """Verify the release errors, without promotion, when the hidden folder upload fails."""
        gcs.upload.return_value = None

        assert await self._process(backend) == "error"

        gcs.promote.assert_not_called()

    @pytest.mark.asyncio
    async def test_error_when_promotion_fails(
        self, backend: FramedWidgetsBackend, gcs: MagicMock
    ) -> None:
        """Verify the release errors when promoting the hidden folder to semver fails."""
        gcs.promote.return_value = False

        assert await self._process(backend) == "error"

        gcs.promote.assert_awaited_once()


class TestGetSha256sums:
    """Test the _get_sha256sums function."""

    @pytest.mark.asyncio
    async def test_downloads_and_parses(self, backend: FramedWidgetsBackend) -> None:
        """Verify the SHA256SUMS file is downloaded from the release root and parsed."""
        contents = SHA256SUMS_FIXTURE_PATH.read_bytes()
        # backend.gcs_client.download = AsyncMock(return_value=contents)

        with patch.object(backend.gcs_client, "download", new=AsyncMock()) as download:
            download.return_value = contents
            result = await backend._get_sha256sums("1.2.0", "quarantine-bucket")

            download.assert_awaited_once_with("quarantine-bucket", "1.2.0/SHA256SUMS")

        assert result == FramedWidgetsBackend.parse_sha256sums(contents.decode("utf-8"))
        assert len(result) > 0

    @pytest.mark.asyncio
    async def test_raises_when_download_fails(self, backend: FramedWidgetsBackend) -> None:
        """Verify download errors propagate to the caller."""
        # backend.gcs_client.download = AsyncMock(side_effect=RuntimeError("404"))

        with patch.object(
            backend.gcs_client, "download", new=AsyncMock(side_effect=RuntimeError("404"))
        ):
            with pytest.raises(RuntimeError):
                await backend._get_sha256sums("1.2.0", "quarantine-bucket")


class TestParseSha256sums:
    """Test the static parse_sha256sums function."""

    def test_parses_fixture_file(self) -> None:
        """Verify every non-empty line of the fixture file is parsed."""
        contents = SHA256SUMS_FIXTURE_PATH.read_text(encoding="utf-8")
        non_empty_lines = [line for line in contents.splitlines() if line.strip()]

        result = FramedWidgetsBackend.parse_sha256sums(contents)

        assert len(result) == len(non_empty_lines)

        # spot check a couple lines from the fixture
        assert result[0] == (
            "2b9260ca4a3c3fd2fb962be7af0cab84bf6b80dbb7a96566b70d05cf2cf53297",
            "assets/index-ByHKHqWY.js",
        )
        assert (
            "d1702054e4a5017eb7f72655d20cf920b151cee996e825142d5ebcbb91e14957",
            "data.json",
        ) in result

    @pytest.mark.parametrize(
        ("contents", "expected"),
        [
            (f"{SHA_HASH_A}  index.html", [(SHA_HASH_A, "index.html")]),
            (f"{SHA_HASH_A} *index.html", [(SHA_HASH_A, "index.html")]),
            (f"{SHA_HASH_A.upper()}  index.html", [(SHA_HASH_A, "index.html")]),
            (f"{SHA_HASH_A}  my file.png", [(SHA_HASH_A, "my file.png")]),
            (
                f"\n{SHA_HASH_A}  index.html\n\n   \n{SHA_HASH_B}  assets/app.js\n",
                [(SHA_HASH_A, "index.html"), (SHA_HASH_B, "assets/app.js")],
            ),
            ("", []),
        ],
        ids=[
            "text-mode",
            "binary-mode",
            "uppercase-hash",
            "path-with-space",
            "blank-lines",
            "empty",
        ],
    )
    def test_valid_contents(self, contents: str, expected: list[tuple[str, str]]) -> None:
        """Verify valid SHA256SUMS contents are parsed into (hash, path) tuples."""
        assert FramedWidgetsBackend.parse_sha256sums(contents) == expected

    @pytest.mark.parametrize(
        ("contents", "match"),
        [
            (SHA_HASH_A, "Malformed SHA256SUMS line 1"),
            (f"{SHA_HASH_A}  index.html\n{'a' * 63}  app.js", "Invalid SHA256 hash on line 2"),
            (f"{'g' * 64}  index.html", "Invalid SHA256 hash on line 1"),
        ],
        ids=["missing-path", "short-hash", "non-hex-hash"],
    )
    def test_invalid_contents_raise(self, contents: str, match: str) -> None:
        """Verify malformed lines raise a ValueError."""
        with pytest.raises(ValueError, match=match):
            FramedWidgetsBackend.parse_sha256sums(contents)


class TestVerifyReleaseCompleteness:
    """Test the static verify_release_completeness function."""

    def test_happy_path(self) -> None:
        """Verify a GCS listing matching the fixture SHA256SUMS file returns True."""
        parsed = FramedWidgetsBackend.parse_sha256sums(
            SHA256SUMS_FIXTURE_PATH.read_text(encoding="utf-8")
        )

        # create a file entry for each line in the fixture, adding a SHA256SUMS file to better mirror an actual GCS response
        files = [f"1.2.0/{path}" for _, path in parsed] + ["1.2.0/SHA256SUMS"]

        assert FramedWidgetsBackend.verify_release_completeness(parsed, files, "1.2.0") is True

    @pytest.mark.parametrize(
        ("files", "expected"),
        [
            (["1.2.0/index.html", "1.2.0/assets/app.js"], True),
            (
                [
                    "1.2.0/",  # should be ignored
                    "1.2.0/assets/",  # should be ignored
                    "1.2.0/SHA256SUMS",  # will be manually removed
                    "1.2.0/index.html",
                    "1.2.0/assets/app.js",
                ],
                True,
            ),
            (["1.2.0/index.html", "1.2.0/SHA256SUMS"], False),  # missing assets/app.js
            (
                ["1.2.0/index.html", "1.2.0/assets/app.js", "1.2.0/extra.js"],
                False,
            ),  # has an extra file
            ([], False),  # empty list from GCS
        ],
        ids=["complete", "ignores-folders-and-sha256sums", "missing-file", "extra-file", "empty"],
    )
    def test_completeness(self, files: list[str], expected: bool) -> None:
        """Verify files listed in SHA256SUMS are compared against the GCS listing."""
        parsed = [(SHA_HASH_A, "index.html"), (SHA_HASH_B, "assets/app.js")]

        assert FramedWidgetsBackend.verify_release_completeness(parsed, files, "1.2.0") is expected

    def test_strips_release_prefix_only(self) -> None:
        """Verify file names starting with release characters are not over-stripped."""
        parsed = [(SHA_HASH_A, "1-logo.png")]

        assert (
            FramedWidgetsBackend.verify_release_completeness(parsed, ["1.2.0/1-logo.png"], "1.2.0")
            is True
        )

    def test_empty_manifest_is_incomplete(self) -> None:
        """Verify an empty SHA256SUMS manifest returns False."""
        assert (
            FramedWidgetsBackend.verify_release_completeness([], ["1.2.0/index.html"], "1.2.0")
            is False
        )


class TestVerifyReleaseChecksums:
    """Test the static verify_release_checksums function."""

    # relative path -> file contents
    FILES = {
        "index.html": b"<html></html>",
        "assets/app.js": b"console.log('hi');",
        "horoscope/aries.svg": b"<svg></svg>",
    }

    @pytest.fixture(name="release_dir")
    def fixture_release_dir(self, tmp_path: Path) -> Path:
        """Write the release files to a local release folder, mirroring a downloaded release."""
        release_dir = tmp_path / "1.2.0"

        for relative_path, contents in self.FILES.items():
            local_path = release_dir / relative_path
            local_path.parent.mkdir(parents=True, exist_ok=True)
            local_path.write_bytes(contents)

        return release_dir

    @pytest.fixture(name="parsed")
    def fixture_parsed(self) -> list[tuple[str, str]]:
        """Return SHA256SUMS entries matching the release files."""
        return [
            (hashlib.sha256(contents).hexdigest(), relative_path)
            for relative_path, contents in self.FILES.items()
        ]

    @pytest.fixture(name="local_files")
    def fixture_local_files(self, release_dir: Path) -> list[str]:
        """Return the local paths of the release files."""
        return [str(release_dir / relative_path) for relative_path in self.FILES]

    def test_all_files_match(
        self,
        parsed: list[tuple[str, str]],
        local_files: list[str],
        release_dir: Path,
        caplog: LogCaptureFixture,
        filter_caplog: Any,
    ) -> None:
        """Verify True is returned and nothing is reported when all hashes match."""
        caplog.set_level(logging.INFO)

        with patch(
            "merino.providers.widgets.iframed.backends.framed.sentry_sdk.capture_message"
        ) as mock_capture_message:
            assert (
                FramedWidgetsBackend.verify_release_checksums(
                    parsed, local_files, str(release_dir), "test1", "1.2.0"
                )
                is True
            )

        mock_capture_message.assert_not_called()
        assert (
            filter_caplog(caplog.records, "merino.providers.widgets.iframed.backends.framed") == []
        )

    def test_uppercase_hashes_match(self, local_files: list[str], release_dir: Path) -> None:
        """Verify uppercase hashes in SHA256SUMS match once normalized by parse_sha256sums."""
        parsed = FramedWidgetsBackend.parse_sha256sums(
            "\n".join(
                f"{hashlib.sha256(contents).hexdigest().upper()}  {relative_path}"
                for relative_path, contents in self.FILES.items()
            )
        )

        assert (
            FramedWidgetsBackend.verify_release_checksums(
                parsed, local_files, str(release_dir), "test1", "1.2.0"
            )
            is True
        )

    def test_no_files_passes(self, release_dir: Path) -> None:
        """Verify no files to check returns True (emptiness is verify_release_completeness's job)."""
        assert (
            FramedWidgetsBackend.verify_release_checksums(
                [], [], str(release_dir), "test1", "1.2.0"
            )
            is True
        )

    def test_logs_to_sentry_and_returns_false_when_hash_mismatches(
        self,
        parsed: list[tuple[str, str]],
        local_files: list[str],
        release_dir: Path,
        caplog: LogCaptureFixture,
        filter_caplog: Any,
    ) -> None:
        """Verify a file changed after SHA256SUMS was generated is logged, sent to Sentry, and fails."""
        caplog.set_level(logging.INFO)
        (release_dir / "horoscope/aries.svg").write_bytes(b"<svg>tampered</svg>")

        with patch(
            "merino.providers.widgets.iframed.backends.framed.sentry_sdk.capture_message"
        ) as mock_capture_message:
            result = FramedWidgetsBackend.verify_release_checksums(
                parsed, local_files, str(release_dir), "test1", "1.2.0"
            )

        assert result is False

        # verify the Sentry event, including the context set by the scope callback
        mock_capture_message.assert_called_once()
        assert mock_capture_message.call_args.args == (
            "test1 release 1.2.0 failed SHA256 verification",
        )
        assert mock_capture_message.call_args.kwargs["level"] == "error"

        scope = MagicMock()
        mock_capture_message.call_args.kwargs["scope"](scope)
        context_name, context = scope.set_context.call_args.args
        assert context_name == "sha256 verification failures"
        assert context["id"] == "test1"
        assert context["release"] == "1.2.0"
        assert list(context["failures"]) == ["horoscope/aries.svg"]

        error_records = filter_caplog(
            caplog.records,
            "merino.providers.widgets.iframed.backends.framed",
        )

        assert len(error_records) == 1
        assert error_records[0].message == "Framed widget release failed SHA256 verification"
        assert error_records[0].levelname == "INFO"
        assert error_records[0].__dict__["id"] == "test1"
        assert error_records[0].__dict__["release"] == "1.2.0"
        assert error_records[0].__dict__["failures"]["horoscope/aries.svg"].startswith("expected ")

    def test_multiple_failures_reported_once(
        self,
        parsed: list[tuple[str, str]],
        local_files: list[str],
        release_dir: Path,
        caplog: LogCaptureFixture,
        filter_caplog: Any,
    ) -> None:
        """Verify every failing file is checked, and reported in a single Sentry event."""
        caplog.set_level(logging.INFO)
        (release_dir / "index.html").write_bytes(b"changed")
        (release_dir / "assets/app.js").write_bytes(b"changed")

        with patch(
            "merino.providers.widgets.iframed.backends.framed.sentry_sdk.capture_message"
        ) as mock_capture_message:
            result = FramedWidgetsBackend.verify_release_checksums(
                parsed, local_files, str(release_dir), "test1", "1.2.0"
            )

        assert result is False
        mock_capture_message.assert_called_once()

        error_records = filter_caplog(
            caplog.records,
            "merino.providers.widgets.iframed.backends.framed",
        )

        assert len(error_records) == 1
        assert set(error_records[0].__dict__["failures"]) == {"index.html", "assets/app.js"}

    def test_unlisted_file_fails(
        self,
        parsed: list[tuple[str, str]],
        local_files: list[str],
        release_dir: Path,
        caplog: LogCaptureFixture,
        filter_caplog: Any,
    ) -> None:
        """Verify a downloaded file with no SHA256SUMS entry fails."""
        caplog.set_level(logging.INFO)
        extra_file = release_dir / "extra.js"
        extra_file.write_bytes(b"surprise")

        with patch(
            "merino.providers.widgets.iframed.backends.framed.sentry_sdk.capture_message"
        ) as mock_capture_message:
            result = FramedWidgetsBackend.verify_release_checksums(
                parsed, local_files + [str(extra_file)], str(release_dir), "test1", "1.2.0"
            )

        assert result is False
        mock_capture_message.assert_called_once()

        error_records = filter_caplog(
            caplog.records,
            "merino.providers.widgets.iframed.backends.framed",
        )

        assert len(error_records) == 1
        assert error_records[0].__dict__["failures"] == {"extra.js": "not listed in SHA256SUMS"}

    def test_unreadable_file_fails(
        self,
        parsed: list[tuple[str, str]],
        local_files: list[str],
        release_dir: Path,
        caplog: LogCaptureFixture,
        filter_caplog: Any,
    ) -> None:
        """Verify a file that cannot be read fails rather than raising."""
        caplog.set_level(logging.INFO)

        with (
            patch("builtins.open", side_effect=OSError("permission denied")),
            patch(
                "merino.providers.widgets.iframed.backends.framed.sentry_sdk.capture_message"
            ) as mock_capture_message,
        ):
            result = FramedWidgetsBackend.verify_release_checksums(
                parsed, local_files, str(release_dir), "test1", "1.2.0"
            )

        assert result is False
        mock_capture_message.assert_called_once()

        error_records = filter_caplog(
            caplog.records,
            "merino.providers.widgets.iframed.backends.framed",
        )

        assert len(error_records) == 1
        assert error_records[0].__dict__["failures"] == {
            relative_path: "unreadable: permission denied" for relative_path in self.FILES
        }


class TestWizScan:
    """Test the wiz_scan function."""

    @pytest.fixture(name="wiz_credentials")
    def fixture_wiz_credentials(self):
        """Patch in Wiz credentials, which are empty in the testing config."""
        with (
            patch("merino.providers.widgets.iframed.backends.framed._wiz_client_id", "test-id"),
            patch(
                "merino.providers.widgets.iframed.backends.framed._wiz_client_secret",
                "test-secret",
            ),
        ):
            yield

    @staticmethod
    def build_process_mock(
        stdout: bytes = b"", stderr: bytes = b"", returncode: int = 0
    ) -> MagicMock:
        """Return a mock of the asyncio subprocess returned by create_subprocess_exec."""
        process = MagicMock()
        process.communicate = AsyncMock(return_value=(stdout, stderr))
        process.wait = AsyncMock()
        process.returncode = returncode

        return process

    @pytest.mark.asyncio
    @pytest.mark.usefixtures("wiz_credentials")
    async def test_returns_true_when_scan_passes(
        self,
        backend: FramedWidgetsBackend,
        caplog: LogCaptureFixture,
        filter_caplog: Any,
    ) -> None:
        """Verify a passing scan runs the Wiz CLI with credentials and returns True."""
        caplog.set_level(logging.INFO)
        process = self.build_process_mock(stdout=json.dumps(build_wiz_json()).encode())

        with (
            patch(
                "merino.providers.widgets.iframed.backends.framed.asyncio.create_subprocess_exec",
                new=AsyncMock(return_value=process),
            ) as mock_create_subprocess_exec,
            patch(
                "merino.providers.widgets.iframed.backends.framed.sentry_sdk.capture_message"
            ) as mock_capture_message,
        ):
            result = await backend.wiz_scan(
                local_directory="/downloads/1.0.0", widget_id="test1", release="1.0.0"
            )

        assert result is True
        mock_capture_message.assert_not_called()

        # verify the CLI is called with the expected args, and the credentials are passed via env
        assert list(mock_create_subprocess_exec.call_args.args) == (
            FramedWidgetsBackend.build_wiz_args(
                local_directory="/downloads/1.0.0", widget_id="test1", release="1.0.0"
            )
        )
        env = mock_create_subprocess_exec.call_args.kwargs["env"]
        assert env["WIZ_CLIENT_ID"] == "test-id"
        assert env["WIZ_CLIENT_SECRET"] == "test-secret"

        records = filter_caplog(
            caplog.records,
            "merino.providers.widgets.iframed.backends.framed",
        )

        assert len(records) == 1
        assert records[0].message == "test1 release 1.0.0 passed Wiz scan."

    @pytest.mark.parametrize(
        ("client_id", "client_secret"),
        [("", "test-secret"), ("test-id", ""), ("", "")],
        ids=["missing-id", "missing-secret", "missing-both"],
    )
    @pytest.mark.asyncio
    async def test_returns_false_when_credentials_missing(
        self,
        backend: FramedWidgetsBackend,
        client_id: str,
        client_secret: str,
        caplog: LogCaptureFixture,
        filter_caplog: Any,
    ) -> None:
        """Verify the scan fails without running the Wiz CLI when credentials are missing."""
        caplog.set_level(logging.INFO)

        with (
            patch("merino.providers.widgets.iframed.backends.framed._wiz_client_id", client_id),
            patch(
                "merino.providers.widgets.iframed.backends.framed._wiz_client_secret",
                client_secret,
            ),
            patch(
                "merino.providers.widgets.iframed.backends.framed.asyncio.create_subprocess_exec",
                new=AsyncMock(),
            ) as mock_create_subprocess_exec,
            patch(
                "merino.providers.widgets.iframed.backends.framed.sentry_sdk.capture_message"
            ) as mock_capture_message,
        ):
            result = await backend.wiz_scan(
                local_directory="/downloads/1.0.0", widget_id="test1", release="1.0.0"
            )

        assert result is False
        mock_create_subprocess_exec.assert_not_called()
        mock_capture_message.assert_called_once()
        assert mock_capture_message.call_args.args == (
            "test1 release 1.0.0 failed Wiz scan: Wiz credentials are not configured",
        )

        error_records = filter_caplog(
            caplog.records,
            "merino.providers.widgets.iframed.backends.framed",
        )

        assert len(error_records) == 1
        assert error_records[0].message == "Framed widget release failed Wiz scan"
        # logged at info so the Sentry logging integration doesn't create a duplicate event
        assert error_records[0].levelname == "INFO"
        assert error_records[0].__dict__["reason"] == "Wiz credentials are not configured"

    @pytest.mark.asyncio
    @pytest.mark.usefixtures("wiz_credentials")
    async def test_logs_to_sentry_and_returns_false_when_cli_fails_to_start(
        self,
        backend: FramedWidgetsBackend,
        caplog: LogCaptureFixture,
        filter_caplog: Any,
    ) -> None:
        """Verify an error starting the Wiz CLI is logged, sent to Sentry, and fails the scan."""
        caplog.set_level(logging.INFO)
        error = FileNotFoundError("/usr/local/bin/wizcli")

        with (
            patch(
                "merino.providers.widgets.iframed.backends.framed.asyncio.create_subprocess_exec",
                new=AsyncMock(side_effect=error),
            ),
            patch(
                "merino.providers.widgets.iframed.backends.framed.sentry_sdk.capture_exception"
            ) as mock_capture_exception,
            patch(
                "merino.providers.widgets.iframed.backends.framed.sentry_sdk.capture_message"
            ) as mock_capture_message,
        ):
            result = await backend.wiz_scan(
                local_directory="/downloads/1.0.0", widget_id="test1", release="1.0.0"
            )

        assert result is False
        mock_capture_exception.assert_called_once_with(error)
        mock_capture_message.assert_not_called()

        error_records = filter_caplog(
            caplog.records,
            "merino.providers.widgets.iframed.backends.framed",
        )

        assert len(error_records) == 1
        assert error_records[0].__dict__["reason"] == "Wiz CLI failed to start"
        assert error_records[0].__dict__["id"] == "test1"
        assert error_records[0].__dict__["release"] == "1.0.0"

    @pytest.mark.asyncio
    @pytest.mark.usefixtures("wiz_credentials")
    async def test_kills_process_and_returns_false_when_scan_times_out(
        self,
        backend: FramedWidgetsBackend,
        caplog: LogCaptureFixture,
        filter_caplog: Any,
    ) -> None:
        """Verify a scan exceeding the timeout is killed, logged, sent to Sentry, and fails."""
        caplog.set_level(logging.INFO)

        async def slow_communicate() -> tuple[bytes, bytes]:
            # don't love sleep-based test conditions, but...
            await asyncio.sleep(1)
            return b"", b""

        process = self.build_process_mock()
        process.communicate = AsyncMock(side_effect=slow_communicate)

        with (
            patch("merino.providers.widgets.iframed.backends.framed._wiz_scan_timeout", 0.01),
            patch(
                "merino.providers.widgets.iframed.backends.framed.asyncio.create_subprocess_exec",
                new=AsyncMock(return_value=process),
            ),
            patch(
                "merino.providers.widgets.iframed.backends.framed.sentry_sdk.capture_message"
            ) as mock_capture_message,
        ):
            result = await backend.wiz_scan(
                local_directory="/downloads/1.0.0", widget_id="test1", release="1.0.0"
            )

        assert result is False
        process.kill.assert_called_once()
        process.wait.assert_awaited_once()
        mock_capture_message.assert_called_once()

        error_records = filter_caplog(
            caplog.records,
            "merino.providers.widgets.iframed.backends.framed",
        )

        assert len(error_records) == 1
        assert error_records[0].__dict__["reason"] == "Wiz scan timed out"

    @pytest.mark.asyncio
    @pytest.mark.usefixtures("wiz_credentials")
    async def test_logs_to_sentry_and_returns_false_when_output_is_not_json(
        self,
        backend: FramedWidgetsBackend,
        caplog: LogCaptureFixture,
        filter_caplog: Any,
    ) -> None:
        """Verify non-JSON output is logged and sent to Sentry with the return code and stderr."""
        caplog.set_level(logging.INFO)
        process = self.build_process_mock(
            stdout=b"not json", stderr=b"authentication failed", returncode=1
        )

        with (
            patch(
                "merino.providers.widgets.iframed.backends.framed.asyncio.create_subprocess_exec",
                new=AsyncMock(return_value=process),
            ),
            patch(
                "merino.providers.widgets.iframed.backends.framed.sentry_sdk.capture_message"
            ) as mock_capture_message,
        ):
            result = await backend.wiz_scan(
                local_directory="/downloads/1.0.0", widget_id="test1", release="1.0.0"
            )

        assert result is False
        mock_capture_message.assert_called_once()

        error_records = filter_caplog(
            caplog.records,
            "merino.providers.widgets.iframed.backends.framed",
        )

        assert len(error_records) == 1
        assert error_records[0].__dict__["reason"] == "Wiz scan output was not valid JSON"
        assert error_records[0].__dict__["returncode"] == 1
        assert error_records[0].__dict__["stderr"] == "authentication failed"

    @pytest.mark.asyncio
    @pytest.mark.usefixtures("wiz_credentials")
    async def test_logs_to_sentry_and_returns_false_when_scan_does_not_pass(
        self,
        backend: FramedWidgetsBackend,
        caplog: LogCaptureFixture,
        filter_caplog: Any,
    ) -> None:
        """Verify a failed scan is logged and sent to Sentry with a summary of the results."""
        caplog.set_level(logging.INFO)
        wiz_json = build_wiz_json(verdict="FAILED_BY_POLICY", malware_count=2)
        process = self.build_process_mock(stdout=json.dumps(wiz_json).encode())

        with (
            patch(
                "merino.providers.widgets.iframed.backends.framed.asyncio.create_subprocess_exec",
                new=AsyncMock(return_value=process),
            ),
            patch(
                "merino.providers.widgets.iframed.backends.framed.sentry_sdk.capture_message"
            ) as mock_capture_message,
        ):
            result = await backend.wiz_scan(
                local_directory="/downloads/1.0.0", widget_id="test1", release="1.0.0"
            )

        assert result is False

        expected_details = {
            "id": "test1",
            "release": "1.0.0",
            "reason": "Wiz scan did not pass",
            "state": "SUCCESS",
            "verdict": "FAILED_BY_POLICY",
            "malware_count": 2,
            "files_scanned_count": 19,
        }

        # verify the Sentry event, including the context set by the scope callback
        mock_capture_message.assert_called_once()
        assert mock_capture_message.call_args.args == (
            "test1 release 1.0.0 failed Wiz scan: Wiz scan did not pass",
        )
        assert mock_capture_message.call_args.kwargs["level"] == "error"

        scope = MagicMock()
        mock_capture_message.call_args.kwargs["scope"](scope)
        scope.set_context.assert_called_once_with("wiz scan failure", expected_details)

        error_records = filter_caplog(
            caplog.records,
            "merino.providers.widgets.iframed.backends.framed",
        )

        assert len(error_records) == 1
        for key, value in expected_details.items():
            assert error_records[0].__dict__[key] == value


class TestBuildWizArgs:
    """Test the static build_wiz_args function."""

    def test_build_wiz_args(self) -> None:
        """Verify the Wiz CLI args scan the given directory and output parseable JSON."""
        assert FramedWidgetsBackend.build_wiz_args(
            local_directory="/downloads/1.0.0", widget_id="test1", release="1.0.0"
        ) == [
            "/usr/local/bin/wizcli",
            "scan",
            "dir",
            "/downloads/1.0.0",
            "--stdout=json",
            "--no-color",
            "--no-style",
            "--name=test1-1.0.0",
        ]


class TestCheckWizScan:
    """Test the static check_wiz_scan function."""

    @pytest.mark.parametrize(
        ("wiz_json", "expected"),
        [
            (build_wiz_json(), True),
            (build_wiz_json(state="FAILED"), False),
            (build_wiz_json(verdict="FAILED_BY_POLICY"), False),
            (build_wiz_json(malware_count=1), False),
            (build_wiz_json(files_scanned_count=0), False),
            ({"status": {"state": "SUCCESS", "verdict": "PASSED_BY_POLICY"}}, False),
            (
                {
                    "status": {"state": "SUCCESS", "verdict": "PASSED_BY_POLICY"},
                    "result": {"analytics": {"filesScannedCount": "19", "malware": {}}},
                },
                False,
            ),
            ({}, False),
            ([], False),
            (None, False),
            ({"status": "SUCCESS", "result": "error"}, False),
            (
                {
                    "status": {"state": "SUCCESS", "verdict": "PASSED_BY_POLICY"},
                    "result": {"analytics": {"filesScannedCount": 19, "malware": [0]}},
                },
                False,
            ),
        ],
        ids=[
            "passed",
            "state-not-success",
            "verdict-not-passed",
            "malware-found",
            "no-files-scanned",
            "missing-result",
            "non-numeric-counts",
            "empty",
            "not-a-dict",
            "none",
            "non-dict-sections",
            "non-dict-malware",
        ],
    )
    def test_check_wiz_scan(self, wiz_json: Any, expected: bool) -> None:
        """Verify a scan only passes when every check passes and all fields are present."""
        assert FramedWidgetsBackend.check_wiz_scan(wiz_json) is expected


class TestSummarizeWizScan:
    """Test the static summarize_wiz_scan function."""

    def test_summarizes_all_fields(self) -> None:
        """Verify the checked fields are pulled out of the Wiz output."""
        assert FramedWidgetsBackend.summarize_wiz_scan(
            build_wiz_json(verdict="FAILED_BY_POLICY", malware_count=2)
        ) == {
            "state": "SUCCESS",
            "verdict": "FAILED_BY_POLICY",
            "malware_count": 2,
            "files_scanned_count": 19,
        }

    @pytest.mark.parametrize(
        ("wiz_json", "expected"),
        [
            (
                {"status": {"state": "SUCCESS"}},
                {
                    "state": "SUCCESS",
                    "verdict": None,
                    "malware_count": None,
                    "files_scanned_count": None,
                },
            ),
            (
                {"result": {"analytics": {"filesScannedCount": 19}}},
                {
                    "state": None,
                    "verdict": None,
                    "malware_count": None,
                    "files_scanned_count": 19,
                },
            ),
            (
                {"status": None, "result": None},
                {
                    "state": None,
                    "verdict": None,
                    "malware_count": None,
                    "files_scanned_count": None,
                },
            ),
            (
                [],
                {
                    "state": None,
                    "verdict": None,
                    "malware_count": None,
                    "files_scanned_count": None,
                },
            ),
            (
                "error",
                {
                    "state": None,
                    "verdict": None,
                    "malware_count": None,
                    "files_scanned_count": None,
                },
            ),
            (
                {"status": ["SUCCESS"], "result": "error"},
                {
                    "state": None,
                    "verdict": None,
                    "malware_count": None,
                    "files_scanned_count": None,
                },
            ),
            (
                {"result": {"analytics": "error"}},
                {
                    "state": None,
                    "verdict": None,
                    "malware_count": None,
                    "files_scanned_count": None,
                },
            ),
            (
                {"result": {"analytics": {"filesScannedCount": 19, "malware": 0}}},
                {
                    "state": None,
                    "verdict": None,
                    "malware_count": None,
                    "files_scanned_count": 19,
                },
            ),
        ],
        ids=[
            "missing-result",
            "missing-status-and-malware",
            "null-sections",
            "not-a-dict",
            "string",
            "non-dict-status-and-result",
            "non-dict-analytics",
            "non-dict-malware",
        ],
    )
    def test_missing_fields_are_none(self, wiz_json: Any, expected: dict[str, Any]) -> None:
        """Verify missing sections and fields map to None rather than raising."""
        assert FramedWidgetsBackend.summarize_wiz_scan(wiz_json) == expected


class TestBuildFileUploadList:
    """Test the static _build_file_upload_list function."""

    HIDDEN_FOLDER = "_pre_release_20261208143005"

    def test_maps_local_files_to_hidden_folder(self) -> None:
        """Verify each local file is paired with its upload name in the hidden folder."""
        local_files = [
            "/local/abc/1.2.0/index.html",
            "/local/abc/1.2.0/images/boop.png",
            "/local/abc/1.2.0/assets/app-1.2.0.js",
        ]

        result = FramedWidgetsBackend._build_file_upload_list(
            local_files=local_files, release="1.2.0", hidden_folder=self.HIDDEN_FOLDER
        )

        assert result == [
            (local_files[0], f"{self.HIDDEN_FOLDER}/index.html"),
            (local_files[1], f"{self.HIDDEN_FOLDER}/images/boop.png"),
            (local_files[2], f"{self.HIDDEN_FOLDER}/assets/app-1.2.0.js"),
        ]

    def test_returns_none_if_any_file_is_invalid(self, caplog: LogCaptureFixture) -> None:
        """Verify a single invalid local path fails the whole list."""
        release = "1.2.0"

        result = FramedWidgetsBackend._build_file_upload_list(
            local_files=[f"/local/abc/{release}/index.html", "/local/abc/1.3.0/index.html"],
            release=release,
            hidden_folder=self.HIDDEN_FOLDER,
        )

        assert result is None

    def test_returns_none_for_no_files(self) -> None:
        """Verify an empty input returns None."""
        assert (
            FramedWidgetsBackend._build_file_upload_list(
                local_files=[], release="1.2.0", hidden_folder=self.HIDDEN_FOLDER
            )
            is None
        )


class TestPrepareUploadFileName:
    """Tests against the _prepare_upload_file_name function."""

    def test_happy_path(self) -> None:
        """Test the file name is generated as expected."""
        release = "1.2.0"
        file_path = f"/local/files/{release}/images/boop.png"
        hidden_folder = "_pre_release_202612081503"

        assert (
            FramedWidgetsBackend._prepare_upload_file_name(
                local_file_path=file_path, release=release, hidden_folder=hidden_folder
            )
            == f"{hidden_folder}/images/boop.png"
        )

    def test_happy_path_versioned_file_name(self) -> None:
        """Test the file name is generated as expected when file name has a version."""
        release = "1.2.0"
        file_path = f"/local/files/{release}/images/beep-{release}.js"
        hidden_folder = "_pre_release_202612081503"

        assert (
            FramedWidgetsBackend._prepare_upload_file_name(
                local_file_path=file_path, release=release, hidden_folder=hidden_folder
            )
            == f"{hidden_folder}/images/beep-{release}.js"
        )

    @pytest.mark.parametrize(
        ("file_path", "release", "hidden_folder"),
        [
            ("", "1.2.0", "_pre_release"),
            ("/local/file/1.2.0/images/boop.png", "", "_pre_release"),
            ("/local/file/1.2.0/images/boop.png", "1.2.0", ""),
            ("", "", ""),
            ("/local/file/missing_release", "1.2.0", "_pre_release"),
        ],
    )
    def test_returns_none_if_any_params_empty_or_path_missing_release(
        self, file_path: str, release: str, hidden_folder: str, caplog: LogCaptureFixture
    ) -> None:
        """Test that any empty param results in a None result."""
        caplog.set_level(logging.WARNING)

        assert (
            FramedWidgetsBackend._prepare_upload_file_name(
                local_file_path=file_path, release=release, hidden_folder=hidden_folder
            )
            is None
        )

        records = [
            r for r in caplog.records if "Failed to create an upload file name" in r.message
        ]

        # process should stop after the first upload failure, so even though there are
        # two files to upload, the process ends when the first fails
        assert len(records) == 1
        assert records[0].__dict__["file_path"] == file_path


class TestCreateHiddenFolderName:
    """Test the static _create_hidden_folder_name function."""

    @freezegun.freeze_time("2026-12-08 14:30:05")
    def test_formats_current_timestamp(self) -> None:
        """Verify the folder name has the expected prefix and the current timestamp."""
        assert FramedWidgetsBackend._create_hidden_folder_name() == "_pre_release_20261208143005"

    @freezegun.freeze_time("2026-12-08 14:30:05")
    def test_hidden_folder_is_not_valid_semver(self) -> None:
        """Verify the hidden folder is not valid semver."""
        hidden = FramedWidgetsBackend._create_hidden_folder_name()

        # make sure it's not a valid semver
        assert not semver.Version.is_valid(hidden)

        # double check that if a semver gets in the path, it's ignored
        assert FramedWidgetsBackend.get_highest_semver({f"{hidden}/1.2.0"}) is None


class TestUploadReleaseToHiddenFolder:
    """Test the _upload_release_to_hidden_folder function."""

    HIDDEN_FOLDER = "_pre_release_20261208143005"
    LOCAL_FILES = ["/local/abc/1.2.0/index.html", "/local/abc/1.2.0/images/boop.png"]

    @pytest.mark.asyncio
    async def test_happy_path(self, backend: FramedWidgetsBackend) -> None:
        """Verify the upload files names are returned."""
        with patch.object(
            backend, "_upload_release_files", new=AsyncMock(return_value=True)
        ) as mock_upload:
            result = await backend._upload_release_to_hidden_folder(
                widget_id="test1",
                local_files=self.LOCAL_FILES,
                release="1.2.0",
                hidden_folder=self.HIDDEN_FOLDER,
                bucket_name="some-public-bucket",
            )

        assert result == [
            f"{self.HIDDEN_FOLDER}/index.html",
            f"{self.HIDDEN_FOLDER}/images/boop.png",
        ]

        mock_upload.assert_awaited_once_with(
            widget_id="test1",
            release="1.2.0",
            files_to_upload=[
                (self.LOCAL_FILES[0], f"{self.HIDDEN_FOLDER}/index.html"),
                (self.LOCAL_FILES[1], f"{self.HIDDEN_FOLDER}/images/boop.png"),
            ],
            bucket_name="some-public-bucket",
        )

    @pytest.mark.asyncio
    async def test_returns_none_if_upload_list_fails(self, backend: FramedWidgetsBackend) -> None:
        """Verify an invalid local path skips the upload and reports to Sentry."""
        with (
            patch.object(backend, "_upload_release_files", new=AsyncMock()) as mock_upload,
            patch(
                "merino.providers.widgets.iframed.backends.framed.sentry_sdk.capture_message"
            ) as mock_capture_message,
        ):
            result = await backend._upload_release_to_hidden_folder(
                widget_id="test1",
                # local path is 1.3.0, actual release is 1.2.0
                local_files=["/local/abc/1.3.0/index.html"],
                release="1.2.0",
                hidden_folder=self.HIDDEN_FOLDER,
                bucket_name="some-public-bucket",
            )

        assert result is None
        mock_upload.assert_not_awaited()
        mock_capture_message.assert_called_once()

    @pytest.mark.asyncio
    async def test_returns_none_if_upload_fails(self, backend: FramedWidgetsBackend) -> None:
        """Verify a failed upload returns None and reports to Sentry once."""
        with (
            patch.object(backend, "_upload_release_files", new=AsyncMock(return_value=False)),
            patch.object(backend, "_delete_remote_folder", new=AsyncMock(return_value=True)),
            patch(
                "merino.providers.widgets.iframed.backends.framed.sentry_sdk.capture_message"
            ) as mock_capture_message,
        ):
            result = await backend._upload_release_to_hidden_folder(
                widget_id="test1",
                local_files=self.LOCAL_FILES,
                release="1.2.0",
                hidden_folder=self.HIDDEN_FOLDER,
                bucket_name="some-public-bucket",
            )

        assert result is None
        mock_capture_message.assert_called_once()


class TestUploadReleaseFiles:
    """Test the _upload_release_files function."""

    FILES_TO_UPLOAD = [
        ("/local/abc/1.2.0/index.html", "_pre_release_20261208143005/index.html"),
        ("/local/abc/1.2.0/images/boop.png", "_pre_release_20261208143005/images/boop.png"),
    ]

    @pytest.mark.asyncio
    async def test_returns_true_when_all_files_upload(self, backend: FramedWidgetsBackend) -> None:
        """Verify every file is uploaded and True is returned."""
        with patch.object(
            backend, "_upload_release_file", new=AsyncMock(return_value=True)
        ) as mock_upload:
            result = await backend._upload_release_files(
                widget_id="test1",
                release="1.2.0",
                files_to_upload=self.FILES_TO_UPLOAD,
                bucket_name="some-public-bucket",
            )

        assert result is True
        assert mock_upload.await_count == len(self.FILES_TO_UPLOAD)

        mock_upload.assert_any_await(
            local_file_path="/local/abc/1.2.0/index.html",
            upload_file_name="_pre_release_20261208143005/index.html",
            bucket_name="some-public-bucket",
        )

    @pytest.mark.asyncio
    async def test_returns_false_when_a_file_fails(self, backend: FramedWidgetsBackend) -> None:
        """Verify a single failed upload fails the whole release."""

        # force the index.html file in self.FILES_TO_UPLOAD to fail
        async def upload(local_file_path: str, upload_file_name: str, bucket_name: str) -> bool:
            return not local_file_path.endswith("boop.png")

        with patch.object(backend, "_upload_release_file", new=upload):
            result = await backend._upload_release_files(
                widget_id="test1",
                release="1.2.0",
                files_to_upload=self.FILES_TO_UPLOAD,
                bucket_name="some-public-bucket",
            )

        assert result is False

    @pytest.mark.asyncio
    async def test_returns_false_and_logs_when_a_file_raises(
        self, backend: FramedWidgetsBackend, caplog: LogCaptureFixture
    ) -> None:
        """Verify an exception in an upload task fails the release and logs a warning."""
        caplog.set_level(logging.WARNING)

        async def upload(local_file_path: str, upload_file_name: str, bucket_name: str) -> bool:
            raise RuntimeError("boom")

        with patch.object(backend, "_upload_release_file", new=upload):
            result = await backend._upload_release_files(
                widget_id="test1",
                release="1.2.0",
                files_to_upload=self.FILES_TO_UPLOAD,
                bucket_name="some-public-bucket",
            )

        assert result is False

        records = [r for r in caplog.records if "failed to upload" in r.message]

        # process should stop after the first upload failure, so even though there are
        # two files to upload, the process ends when the first fails
        assert len(records) == 1
        assert records[0].__dict__["file"] == "/local/abc/1.2.0/index.html"
        assert records[0].__dict__["exception"] == "boom"

    @pytest.mark.asyncio
    async def test_returns_false_and_records_metric_on_timeout(
        self, backend: FramedWidgetsBackend, statsd_mock
    ) -> None:
        """Verify a timed out upload fails the release without raising and records a metric."""

        # don't love time-based tests, but forces an upload to timeout
        async def upload(local_file_path: str, upload_file_name: str, bucket_name: str) -> bool:
            if local_file_path.endswith("boop.png"):
                # much longer than the patched value of 0.01 below
                await asyncio.sleep(10)

            return True

        with (
            patch.object(backend, "_upload_release_file", new=upload),
            patch(
                "merino.providers.widgets.iframed.backends.framed._upload_release_timeout", 0.01
            ),
        ):
            result = await backend._upload_release_files(
                widget_id="test1",
                release="1.2.0",
                files_to_upload=self.FILES_TO_UPLOAD,
                bucket_name="some-public-bucket",
            )

        assert result is False

        statsd_mock.increment.assert_called_once_with(
            "providers.widgets.framed.upload.timeout", tags={"widget": "test1"}
        )


class TestUploadReleaseFile:
    """Test the _upload_release_file function."""

    @pytest.mark.asyncio
    async def test_uploads_file_and_returns_true(self, backend: FramedWidgetsBackend) -> None:
        """Verify the file is uploaded with the expected arguments and returns True."""
        gcs_client = MagicMock()
        gcs_client.upload_from_filename = AsyncMock()

        mocked_cache_control = "public,max-age=3000,immutable"

        with (
            patch.object(backend, "gcs_client", gcs_client),
            patch("merino.providers.widgets.iframed.backends.framed._upload_file_timeout", 42),
            patch(
                "merino.providers.widgets.iframed.backends.framed._gcs_file_cache_control",
                mocked_cache_control,
            ),
        ):
            result = await backend._upload_release_file(
                local_file_path="/local/abc/1.2.0/index.html",
                upload_file_name="_pre_release_20261208143005/index.html",
                bucket_name="some-public-bucket",
            )

        assert result is True
        gcs_client.upload_from_filename.assert_awaited_once_with(
            bucket="some-public-bucket",
            object_name="_pre_release_20261208143005/index.html",
            filename="/local/abc/1.2.0/index.html",
            timeout=42,
            metadata={"Cache-Control": mocked_cache_control},
        )

    @pytest.mark.asyncio
    async def test_returns_false_and_logs_on_error(
        self, backend: FramedWidgetsBackend, caplog: LogCaptureFixture
    ) -> None:
        """Verify an upload error is logged and returns False."""
        caplog.set_level(logging.WARNING)

        gcs_client = MagicMock()
        gcs_client.upload_from_filename = AsyncMock(side_effect=RuntimeError("boom"))

        with patch.object(backend, "gcs_client", gcs_client):
            result = await backend._upload_release_file(
                local_file_path="/local/abc/1.2.0/index.html",
                upload_file_name="_pre_release_20261208143005/index.html",
                bucket_name="some-public-bucket",
            )

        assert result is False

        records = [r for r in caplog.records if "Failed to upload" in r.message]

        assert len(records) == 1
        assert records[0].__dict__["bucket"] == "some-public-bucket"
        assert records[0].__dict__["error"] == "boom"


class TestBuildFileRenameList:
    """Test the static _build_file_rename_list function."""

    HIDDEN_FOLDER = "_pre_release_20261208143005"
    RELEASE = "1.2.0"

    def test_maps_hidden_files_to_semver_folder(self) -> None:
        """Verify each hidden folder file is paired with its semver destination."""
        remote_files = [
            f"{self.HIDDEN_FOLDER}/index.html",
            f"{self.HIDDEN_FOLDER}/images/boop.png",
            f"{self.HIDDEN_FOLDER}/assets/app-{self.RELEASE}.js",
        ]

        result = FramedWidgetsBackend._build_file_rename_list(
            remote_files=remote_files, release=self.RELEASE, hidden_folder=self.HIDDEN_FOLDER
        )

        assert result == [
            (remote_files[0], f"{self.RELEASE}/index.html"),
            (remote_files[1], f"{self.RELEASE}/images/boop.png"),
            (remote_files[2], f"{self.RELEASE}/assets/app-{self.RELEASE}.js"),
        ]

    def test_returns_none_if_any_file_is_outside_hidden_folder(self) -> None:
        """Verify a single file not in the hidden folder fails the whole list."""
        result = FramedWidgetsBackend._build_file_rename_list(
            remote_files=[f"{self.HIDDEN_FOLDER}/index.html", "some_other_folder/index.html"],
            release=self.RELEASE,
            hidden_folder=self.HIDDEN_FOLDER,
        )

        assert result is None

    def test_returns_none_for_no_files(self) -> None:
        """Verify an empty input returns None."""
        assert (
            FramedWidgetsBackend._build_file_rename_list(
                remote_files=[], release=self.RELEASE, hidden_folder=self.HIDDEN_FOLDER
            )
            is None
        )


class TestRenameReleaseFile:
    """Test the _rename_release_file function."""

    ORIGINAL = "_pre_release_20261208143005/images/boop.png"
    NEW = "1.2.0/images/boop.png"

    @pytest.mark.asyncio
    async def test_copies_file_and_returns_true(self, backend: FramedWidgetsBackend) -> None:
        """Verify the file is copied within the bucket with the expected arguments."""
        gcs_client = MagicMock()
        gcs_client.copy = AsyncMock()

        with (
            patch.object(backend, "gcs_client", gcs_client),
            patch("merino.providers.widgets.iframed.backends.framed._rename_file_timeout", 42),
        ):
            result = await backend._rename_release_file(
                original_file_name=self.ORIGINAL,
                new_file_name=self.NEW,
                bucket_name="some-public-bucket",
            )

        assert result is True
        gcs_client.copy.assert_awaited_once_with(
            bucket="some-public-bucket",
            object_name=self.ORIGINAL,
            destination_bucket="some-public-bucket",
            new_name=self.NEW,
            timeout=42,
        )

    @pytest.mark.asyncio
    async def test_returns_false_and_logs_on_error(
        self, backend: FramedWidgetsBackend, caplog: LogCaptureFixture
    ) -> None:
        """Verify a copy error is logged and False is returned."""
        caplog.set_level(logging.WARNING)

        gcs_client = MagicMock()
        gcs_client.copy = AsyncMock(side_effect=RuntimeError("boom"))

        with patch.object(backend, "gcs_client", gcs_client):
            result = await backend._rename_release_file(
                original_file_name=self.ORIGINAL,
                new_file_name=self.NEW,
                bucket_name="some-public-bucket",
            )

        assert result is False

        records = [r for r in caplog.records if "Failed to rename" in r.message]

        assert len(records) == 1
        assert records[0].__dict__["original_file_name"] == self.ORIGINAL
        assert records[0].__dict__["new_file_name"] == self.NEW
        assert records[0].__dict__["error"] == "boom"


class TestRenameReleaseFiles:
    """Test the _rename_release_files function."""

    FILES_TO_RENAME = [
        ("_pre_release_x/index.html", "1.2.0/index.html"),
        ("_pre_release_x/images/boop.png", "1.2.0/images/boop.png"),
    ]

    async def _rename_release_files_helper(self, backend: FramedWidgetsBackend) -> bool:
        """Call _rename_release_files with the shared test inputs."""
        return await backend._rename_release_files(
            widget_id="test1",
            release="1.2.0",
            files_to_rename=self.FILES_TO_RENAME,
            bucket_name="public-bucket",
        )

    @pytest.mark.asyncio
    async def test_returns_true_when_all_files_rename(self, backend: FramedWidgetsBackend) -> None:
        """Verify every file is renamed and True is returned."""
        with patch.object(
            backend, "_rename_release_file", new=AsyncMock(return_value=True)
        ) as mock_rename:
            assert await self._rename_release_files_helper(backend) is True

        assert mock_rename.await_count == len(self.FILES_TO_RENAME)
        mock_rename.assert_any_await(
            original_file_name="_pre_release_x/index.html",
            new_file_name="1.2.0/index.html",
            bucket_name="public-bucket",
        )

    @pytest.mark.asyncio
    async def test_returns_false_when_a_file_fails(self, backend: FramedWidgetsBackend) -> None:
        """Verify a single failed rename fails the whole release."""

        async def rename(original_file_name: str, new_file_name: str, bucket_name: str) -> bool:
            return not new_file_name.endswith("boop.png")

        with patch.object(backend, "_rename_release_file", new=rename):
            assert await self._rename_release_files_helper(backend) is False

    @pytest.mark.asyncio
    async def test_returns_false_and_logs_when_a_file_raises(
        self, backend: FramedWidgetsBackend, caplog: LogCaptureFixture
    ) -> None:
        """Verify an exception in a rename task fails the release and logs a warning."""
        caplog.set_level(logging.WARNING)

        async def rename(original_file_name: str, new_file_name: str, bucket_name: str) -> bool:
            raise RuntimeError("boom")

        with patch.object(backend, "_rename_release_file", new=rename):
            assert await self._rename_release_files_helper(backend) is False

        records = [r for r in caplog.records if "failed to be renamed" in r.message]

        assert len(records) == 1
        assert records[0].__dict__["file"] == "_pre_release_x/index.html"
        assert records[0].__dict__["exception"] == "boom"

    @pytest.mark.asyncio
    async def test_returns_false_and_records_metric_on_timeout(
        self, backend: FramedWidgetsBackend, statsd_mock
    ) -> None:
        """Verify a timed out rename fails the release without raising and records a metric."""

        async def rename(original_file_name: str, new_file_name: str, bucket_name: str) -> bool:
            if new_file_name.endswith("boop.png"):
                await asyncio.sleep(10)

            return True

        with (
            patch.object(backend, "_rename_release_file", new=rename),
            patch(
                "merino.providers.widgets.iframed.backends.framed._rename_release_timeout", 0.01
            ),
        ):
            assert await self._rename_release_files_helper(backend) is False

        statsd_mock.increment.assert_called_once_with(
            "providers.widgets.framed.rename.timeout", tags={"widget": "test1"}
        )


class TestPromoteHiddenReleaseToSemver:
    """Test the _promote_hidden_release_to_semver function."""

    HIDDEN_FOLDER = "_pre_release_20261208143005"
    RELEASE = "1.2.0"
    BUCKET = "some-public-bucket"
    REMOTE_FILES = [f"{HIDDEN_FOLDER}/index.html", f"{HIDDEN_FOLDER}/images/boop.png"]

    async def _promote_proxy(
        self, backend: FramedWidgetsBackend, remote_files: list[str] | None = None
    ) -> bool:
        """Call _promote_hidden_release_to_semver with the shared test inputs."""
        return await backend._promote_hidden_release_to_semver(
            widget_id="test1",
            hidden_folder=self.HIDDEN_FOLDER,
            remote_files=self.REMOTE_FILES if remote_files is None else remote_files,
            release=self.RELEASE,
            bucket_name=self.BUCKET,
        )

    def _delete_call(self, folder: str):
        """Build the expected _delete_remote_folder call for the given folder."""
        return call(widget_id="test1", folder=folder, bucket_name=self.BUCKET)

    @pytest.mark.asyncio
    async def test_returns_true_and_deletes_hidden_folder_on_success(
        self, backend: FramedWidgetsBackend
    ) -> None:
        """Verify a successful rename returns True and only the hidden folder is deleted."""
        with (
            patch.object(
                backend, "_rename_release_files", new=AsyncMock(return_value=True)
            ) as mock_rename,
            patch.object(
                backend, "_delete_remote_folder", new=AsyncMock(return_value=True)
            ) as mock_delete,
            patch(
                "merino.providers.widgets.iframed.backends.framed.sentry_sdk.capture_message"
            ) as mock_capture_message,
        ):
            assert await self._promote_proxy(backend) is True

        mock_rename.assert_awaited_once_with(
            widget_id="test1",
            release=self.RELEASE,
            files_to_rename=[
                (self.REMOTE_FILES[0], f"{self.RELEASE}/index.html"),
                (self.REMOTE_FILES[1], f"{self.RELEASE}/images/boop.png"),
            ],
            bucket_name=self.BUCKET,
        )
        assert mock_delete.await_args_list == [self._delete_call(self.HIDDEN_FOLDER)]
        mock_capture_message.assert_not_called()

    @pytest.mark.asyncio
    async def test_returns_false_if_rename_list_fails(self, backend: FramedWidgetsBackend) -> None:
        """Verify an invalid remote file skips renaming and deleting, and reports to Sentry once."""
        with (
            patch.object(backend, "_rename_release_files", new=AsyncMock()) as mock_rename,
            patch.object(backend, "_delete_remote_folder", new=AsyncMock()) as mock_delete,
            patch(
                "merino.providers.widgets.iframed.backends.framed.sentry_sdk.capture_message"
            ) as mock_capture_message,
        ):
            assert (
                await self._promote_proxy(backend, remote_files=["some_other_folder/index.html"])
                is False
            )

        mock_rename.assert_not_awaited()
        mock_delete.assert_not_awaited()
        mock_capture_message.assert_called_once()

    @pytest.mark.asyncio
    async def test_rolls_back_release_and_deletes_hidden_folder_on_rename_failure(
        self, backend: FramedWidgetsBackend
    ) -> None:
        """Verify a failed rename deletes the partial release, then the hidden folder."""
        with (
            patch.object(backend, "_rename_release_files", new=AsyncMock(return_value=False)),
            patch.object(
                backend, "_delete_remote_folder", new=AsyncMock(return_value=True)
            ) as mock_delete,
            patch(
                "merino.providers.widgets.iframed.backends.framed.sentry_sdk.capture_message"
            ) as mock_capture_message,
        ):
            assert await self._promote_proxy(backend) is False

        assert mock_delete.await_args_list == [
            self._delete_call(self.RELEASE),
            self._delete_call(self.HIDDEN_FOLDER),
        ]
        mock_capture_message.assert_called_once()

    @pytest.mark.asyncio
    async def test_reports_failed_rollback_to_sentry(self, backend: FramedWidgetsBackend) -> None:
        """Verify a failed rollback sends a second Sentry error, and the hidden folder is still deleted."""
        with (
            patch.object(backend, "_rename_release_files", new=AsyncMock(return_value=False)),
            patch.object(
                backend, "_delete_remote_folder", new=AsyncMock(return_value=False)
            ) as mock_delete,
            patch(
                "merino.providers.widgets.iframed.backends.framed.sentry_sdk.capture_message"
            ) as mock_capture_message,
        ):
            assert await self._promote_proxy(backend) is False

        assert mock_delete.await_count == 2
        assert mock_capture_message.call_count == 2


class TestDeleteFile:
    """Test the _delete_file function."""

    FILE_NAME = "_pre_release_20261208143005/images/boop.png"
    BUCKET = "some-public-bucket"

    @pytest.mark.asyncio
    async def test_deletes_file_and_returns_true(self, backend: FramedWidgetsBackend) -> None:
        """Verify the file is deleted with the expected arguments and True is returned."""
        gcs_client = MagicMock()
        gcs_client.delete = AsyncMock()

        with (
            patch.object(backend, "gcs_client", gcs_client),
            patch("merino.providers.widgets.iframed.backends.framed._delete_file_timeout", 42),
        ):
            result = await backend._delete_file(file_name=self.FILE_NAME, bucket_name=self.BUCKET)

        assert result is True
        gcs_client.delete.assert_awaited_once_with(
            bucket=self.BUCKET, object_name=self.FILE_NAME, timeout=42
        )

    @pytest.mark.asyncio
    async def test_returns_false_and_logs_on_error(
        self, backend: FramedWidgetsBackend, caplog: LogCaptureFixture
    ) -> None:
        """Verify a delete error is logged and False is returned."""
        caplog.set_level(logging.WARNING)

        gcs_client = MagicMock()
        gcs_client.delete = AsyncMock(side_effect=RuntimeError("boom"))

        with patch.object(backend, "gcs_client", gcs_client):
            result = await backend._delete_file(file_name=self.FILE_NAME, bucket_name=self.BUCKET)

        assert result is False

        records = [r for r in caplog.records if "Failed to delete" in r.message]

        assert len(records) == 1
        assert records[0].__dict__["file_name"] == self.FILE_NAME
        assert records[0].__dict__["bucket"] == self.BUCKET
        assert records[0].__dict__["error"] == "boom"


class TestDeleteRemoteFolder:
    """Test the _delete_remote_folder function."""

    FOLDER = "_pre_release_20261208143005"
    BUCKET = "some-public-bucket"
    FILE_NAMES = [f"{FOLDER}/index.html", f"{FOLDER}/images/boop.png"]

    async def _delete_remote_folder_proxy(self, backend: FramedWidgetsBackend) -> bool:
        """Call _delete_remote_folder with the shared test inputs."""
        return await backend._delete_remote_folder(
            widget_id="test1", folder=self.FOLDER, bucket_name=self.BUCKET
        )

    def _patch_listing(self, backend: FramedWidgetsBackend, **kwargs: Any) -> Any:
        """Patch _get_release_files_from_bucket with the given AsyncMock kwargs."""
        return patch.object(backend, "_get_release_files_from_bucket", new=AsyncMock(**kwargs))

    @pytest.mark.asyncio
    async def test_deletes_all_files_and_returns_true(self, backend: FramedWidgetsBackend) -> None:
        """Verify every listed file is deleted and True is returned."""
        with (
            self._patch_listing(backend, return_value=self.FILE_NAMES) as mock_listing,
            patch.object(
                backend, "_delete_file", new=AsyncMock(return_value=True)
            ) as mock_delete_file,
        ):
            assert await self._delete_remote_folder_proxy(backend) is True

        mock_listing.assert_awaited_once_with(release=self.FOLDER, bucket_name=self.BUCKET)

        # make sure each file was passed to the _delete_file function
        assert sorted(c.kwargs["file_name"] for c in mock_delete_file.await_args_list) == sorted(
            self.FILE_NAMES
        )

    @pytest.mark.asyncio
    async def test_returns_true_for_empty_folder(self, backend: FramedWidgetsBackend) -> None:
        """Verify an empty folder deletes nothing and returns True."""
        with (
            self._patch_listing(backend, return_value=[]),
            patch.object(backend, "_delete_file", new=AsyncMock()) as mock_delete_file,
        ):
            assert await self._delete_remote_folder_proxy(backend) is True

        mock_delete_file.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_returns_false_when_a_file_fails(self, backend: FramedWidgetsBackend) -> None:
        """Verify a single failed delete returns False."""

        async def delete_file(file_name: str, bucket_name: str) -> bool:
            return not file_name.endswith("boop.png")

        with (
            self._patch_listing(backend, return_value=self.FILE_NAMES),
            patch.object(backend, "_delete_file", new=delete_file),
        ):
            assert await self._delete_remote_folder_proxy(backend) is False

    @pytest.mark.asyncio
    async def test_returns_false_when_a_file_raises(self, backend: FramedWidgetsBackend) -> None:
        """Verify an exception in a delete task returns False instead of raising."""

        async def delete_file(file_name: str, bucket_name: str) -> bool:
            raise RuntimeError("boom")

        with (
            self._patch_listing(backend, return_value=self.FILE_NAMES),
            patch.object(backend, "_delete_file", new=delete_file),
        ):
            assert await self._delete_remote_folder_proxy(backend) is False

    @pytest.mark.asyncio
    async def test_returns_false_and_logs_when_listing_fails(
        self, backend: FramedWidgetsBackend, caplog: LogCaptureFixture
    ) -> None:
        """Verify a listing error skips deletion, logs a warning, and returns False."""
        caplog.set_level(logging.WARNING)

        with (
            self._patch_listing(backend, side_effect=RuntimeError("boom")),
            patch.object(backend, "_delete_file", new=AsyncMock()) as mock_delete_file,
        ):
            assert await self._delete_remote_folder_proxy(backend) is False

        mock_delete_file.assert_not_awaited()

        records = [r for r in caplog.records if "Failed to list files" in r.message]

        assert len(records) == 1
        assert records[0].__dict__["folder"] == self.FOLDER
        assert records[0].__dict__["error"] == "boom"

    @pytest.mark.asyncio
    async def test_returns_false_on_timeout(self, backend: FramedWidgetsBackend) -> None:
        """Verify a timed out delete returns False instead of raising."""

        # ack! time-based tests!
        async def delete_file(file_name: str, bucket_name: str) -> bool:
            if file_name.endswith("boop.png"):
                await asyncio.sleep(10)

            return True

        with (
            self._patch_listing(backend, return_value=self.FILE_NAMES),
            patch.object(backend, "_delete_file", new=delete_file),
            patch("merino.providers.widgets.iframed.backends.framed._delete_folder_timeout", 0.01),
        ):
            assert await self._delete_remote_folder_proxy(backend) is False


class TestReleaseAlreadyPromoted:
    """Test the static _release_already_promoted function."""

    QUARANTINE_FILES = ["1.2.0/SHA256SUMS", "1.2.0/index.html", "1.2.0/assets/app.js"]

    @pytest.mark.parametrize(
        ("public_files", "expected"),
        [
            (["1.2.0/index.html", "1.2.0/assets/app.js"], True),
            (["1.2.0/assets/app.js", "1.2.0/index.html"], True),
            (["1.2.0/index.html"], False),
            (["1.2.0/index.html", "1.2.0/assets/app.js", "1.2.0/extra.js"], False),
            (["1.2.0/index.html", "1.2.0/other.js"], False),
            ([], False),
        ],
        ids=["complete", "order-independent", "partial", "extra-file", "same-count", "empty"],
    )
    def test_already_promoted(self, public_files: list[str], expected: bool) -> None:
        """Verify a release is promoted only when public files match quarantine minus SHA256SUMS."""
        assert (
            FramedWidgetsBackend._release_already_promoted(
                public_files=public_files,
                quarantine_files=self.QUARANTINE_FILES,
                sha256sums_file="1.2.0/SHA256SUMS",
            )
            is expected
        )
