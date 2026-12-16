# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""Integration tests for the Framed Widgets backend."""

import logging
import pytest
import os

from pathlib import Path
from pydantic import HttpUrl

from aiohttp import ClientResponseError
from gcloud.aio.storage import Storage
from google.cloud.storage import Bucket, Client
from pytest import LogCaptureFixture
from typing import Generator
from unittest.mock import AsyncMock, MagicMock, patch

from merino.providers.widgets.iframed.backends.framed import FramedWidgetsBackend
from merino.providers.widgets.iframed.backends.protocol import (
    FramedWidgetGCS,
    FramedWidgetResponse,
)


BUCKET_NAME = "framed-widget"
EMPTY_BUCKET_NAME = "framed-widget-quarantine-empty"
RELEASES = ["1.0.20261030214548", "1.3.20261112182920", "1.4.0"]
FOLDERS_TO_IGNORE = ["bak", "tmp"]
FILES_TO_IGNORE = [
    ("index.html", "text/html"),
    ("stuff.csv", "text/csv"),
    ("poof.png", "image/png"),
]


@pytest.fixture(name="framed_bucket")
def fixture_framed_bucket(gcs_storage_client: Client) -> Generator[Bucket, None, None]:
    """Create a bucket with a few semver release folders, as well as some files that should be ignored."""
    bucket = gcs_storage_client.create_bucket(BUCKET_NAME)

    # actual release folders - following semver naming converntion
    for release in RELEASES:
        bucket.blob(f"{release}/index.html").upload_from_string(
            "<html></html>", content_type="text/html"
        )

    # folders that should be ignored - do not follow semver naming convention
    for folder in FOLDERS_TO_IGNORE:
        bucket.blob(f"{folder}/index.html").upload_from_string(
            "<html></html>", content_type="text/html"
        )

    # files that should be ignored - live at the root, not in a folder
    for file, type in FILES_TO_IGNORE:
        bucket.blob(f"{file}").upload_from_string("...", content_type=type)

    yield bucket

    bucket.delete(force=True)


@pytest.fixture(name="empty_quarantine_bucket")
def fixture_empty_quarantine_bucket(gcs_storage_client: Client) -> Generator[Bucket, None, None]:
    """Create a quarantine bucket with no semver release folders."""
    bucket = gcs_storage_client.create_bucket(EMPTY_BUCKET_NAME)

    yield bucket

    bucket.delete(force=True)


@pytest.fixture(name="backend")
def fixture_backend(async_storage: Storage, framed_bucket: Bucket) -> FramedWidgetsBackend:
    """Return a backend wired to the fake GCS server."""
    backend = FramedWidgetsBackend(gcs_client=async_storage, metrics_client=MagicMock())
    backend.widgets_manifest = [
        FramedWidgetGCS(
            bucket_name=BUCKET_NAME,
            quarantine_bucket_name="",
            cdn_host="framed.example.com",
            enabled=True,
            id="test",
            vendor="mozilla",
        )
    ]

    return backend


class TestFetch:
    """Test fetch against the fake GCS server."""

    @pytest.mark.asyncio
    async def test_returns_latest_release_url(self, backend: FramedWidgetsBackend) -> None:
        """Returns latest semver/url from the bucket."""
        result = await backend.fetch()

        assert result == [
            FramedWidgetResponse(
                enabled=True,
                id="test",
                vendor="mozilla",
                url=HttpUrl("https://framed.example.com/1.4.0/index.html"),
            )
        ]

    @pytest.mark.asyncio
    async def test_picks_up_new_release_on_next_fetch(
        self, backend: FramedWidgetsBackend, framed_bucket: Bucket
    ) -> None:
        """Returns new release added between fetches."""
        first = await backend.fetch()

        assert str(first[0].url) == "https://framed.example.com/1.4.0/index.html"

        # 1.10.0 sorts below 1.4.0 alphabetically, so this also checks semver ordering
        framed_bucket.blob("1.10.0/index.html").upload_from_string(
            "<html></html>", content_type="text/html"
        )

        second = await backend.fetch()

        assert str(second[0].url) == "https://framed.example.com/1.10.0/index.html"

    @pytest.mark.asyncio
    async def test_ignores_prerelease_folders(
        self, backend: FramedWidgetsBackend, framed_bucket: Bucket
    ) -> None:
        """Does not return a pre-release folder."""
        framed_bucket.blob("2.0.0-beta.1/index.html").upload_from_string(
            "<html></html>", content_type="text/html"
        )

        result = await backend.fetch()

        assert str(result[0].url) == "https://framed.example.com/1.4.0/index.html"

    @pytest.mark.asyncio
    async def test_falls_back_to_cache_when_bucket_lookup_fails(
        self, backend: FramedWidgetsBackend
    ) -> None:
        """Returns cached value when lookup against fake GCS fails."""
        first = await backend.fetch()

        # point the widget at a bucket that doesn't exist, so GCS returns a 404
        backend.widgets_manifest[0].bucket_name = "does-not-exist"

        second = await backend.fetch()

        assert second == first

    @pytest.mark.asyncio
    async def test_skips_widget_with_missing_bucket_on_cold_start(
        self, backend: FramedWidgetsBackend
    ) -> None:
        """Omits a widget with a bucket that doesn't exist."""
        backend.widgets_manifest.append(
            FramedWidgetGCS(
                bucket_name="does-not-exist",
                quarantine_bucket_name="",
                cdn_host="missing.example.com",
                enabled=True,
                id="missing",
                vendor="mozilla",
            )
        )

        result = await backend.fetch()

        assert len(result) == len(backend.widgets_manifest) - 1

        # assert the id returned matches the id set in the mocked backend fixture
        assert [w.id for w in result] == ["test"]


class TestGetBucketFolders:
    """Tests against the _get_bucket_folders function."""

    @pytest.mark.asyncio
    async def test_returns_all_folders_in_gcs_bucket(self, backend: FramedWidgetsBackend) -> None:
        """Verify the function returns all folders in the bucket."""
        # combined list to test against
        # (filtering by semver naming convention happens elsewhere)
        expected_folders = RELEASES + FOLDERS_TO_IGNORE

        # get the folders from the GCS bucket
        folders = await backend._get_bucket_folders(bucket_name=BUCKET_NAME)

        # make sure we have the right number of folders
        assert len(folders) == len(expected_folders)

        # make sure each expected folder was found
        for folder in folders:
            assert folder.strip("/") in expected_folders


class TestPromoteWidgetsLatestRelease:
    """Tests that promote_widgets looks up the latest release from each quarantine bucket."""

    @pytest.mark.asyncio
    async def test_processes_latest_semver_from_quarantine_bucket(
        self, backend: FramedWidgetsBackend
    ) -> None:
        """Verify the highest semver is processed for widgets with a quarantine bucket."""
        backend.widgets_manifest.append(
            FramedWidgetGCS(
                bucket_name="public-bucket",
                quarantine_bucket_name=BUCKET_NAME,
                cdn_host="quarantined.example.com",
                enabled=True,
                id="test-quarantine",
                vendor="yahoo",
            )
        )

        with patch.object(
            backend, "_process_release", new=AsyncMock(return_value="skipped")
        ) as process:
            result = await backend.promote_widgets()

        # the "test" widget has no quarantine bucket, so it is skipped
        assert result == {"test-quarantine": "skipped"}
        process.assert_awaited_once_with(backend.widgets_manifest[-1], "1.4.0")

    @pytest.mark.asyncio
    async def test_error_and_logs_to_sentry_when_bucket_lookup_fails(
        self, backend: FramedWidgetsBackend
    ) -> None:
        """Verify a missing quarantine bucket is an error and is reported to Sentry."""
        backend.widgets_manifest.append(
            FramedWidgetGCS(
                bucket_name="public-bucket",
                quarantine_bucket_name="does-not-exist",
                cdn_host="missing.example.com",
                enabled=True,
                id="test-quarantine",
                vendor="yahoo",
            )
        )

        with (
            patch.object(backend, "_process_release", new=AsyncMock()) as process,
            patch(
                "merino.providers.widgets.iframed.backends.framed.sentry_sdk.capture_exception"
            ) as mock_capture_exception,
        ):
            result = await backend.promote_widgets()

        assert result == {"test-quarantine": "error"}
        process.assert_not_called()
        mock_capture_exception.assert_called_once()

    @pytest.mark.asyncio
    async def test_skipped_when_quarantine_bucket_empty(
        self,
        backend: FramedWidgetsBackend,
        empty_quarantine_bucket: Bucket,
        caplog: LogCaptureFixture,
    ) -> None:
        """Verify a quarantine bucket without releases is skipped and not reported to Sentry."""
        caplog.set_level(logging.INFO)
        backend.widgets_manifest.append(
            FramedWidgetGCS(
                bucket_name="public-bucket",
                quarantine_bucket_name=EMPTY_BUCKET_NAME,
                cdn_host="empty.example.com",
                enabled=True,
                id="test-quarantine",
                vendor="yahoo",
            )
        )

        with (
            patch.object(backend, "_process_release", new=AsyncMock()) as process,
            patch(
                "merino.providers.widgets.iframed.backends.framed.sentry_sdk.capture_exception"
            ) as mock_capture_exception,
        ):
            result = await backend.promote_widgets()

        assert result == {"test-quarantine": "skipped"}
        process.assert_not_called()
        mock_capture_exception.assert_not_called()

        records = [r for r in caplog.records if r.message == "Quarantine bucket has no releases"]
        assert len(records) == 1
        assert records[0].__dict__["id"] == "test-quarantine"
        assert records[0].__dict__["bucket"] == EMPTY_BUCKET_NAME


class TestReleaseExistsInBucket:
    """Tests against the _release_exists_in_bucket function."""

    @pytest.mark.asyncio
    async def test_returns_non_empty_list_when_release_exists(
        self, backend: FramedWidgetsBackend
    ) -> None:
        """Verify files are returned if any in the bucket match the release prefix."""
        result = await backend._get_release_files_from_bucket(
            release=RELEASES[0], bucket_name=BUCKET_NAME
        )

        assert len(result) > 0

    @pytest.mark.asyncio
    async def test_returns_empty_list_when_release_does_not_exist(
        self, backend: FramedWidgetsBackend
    ) -> None:
        """Verify no files are returned if none in the bucket match the release prefix."""
        result = await backend._get_release_files_from_bucket(
            release=f"{RELEASES[0]}123", bucket_name=BUCKET_NAME
        )

        assert len(result) == 0


class TestDownloadBlob:
    """Tests against the _download_blob function."""

    @pytest.mark.asyncio
    async def test_downloads_blob_to_tmp_dir(
        self, backend: FramedWidgetsBackend, tmp_path: Path
    ) -> None:
        """Verify the blob is written to tmp_dir/blob_name."""
        # this file is generated in the fixture above
        blob_name = f"{RELEASES[0]}/index.html"

        local_path = await backend._download_blob(
            bucket_name=BUCKET_NAME, blob_name=blob_name, tmp_dir=str(tmp_path)
        )

        assert local_path == os.path.join(tmp_path, blob_name)

    @pytest.mark.asyncio
    async def test_creates_nested_directories(
        self, backend: FramedWidgetsBackend, framed_bucket: Bucket, tmp_path: Path
    ) -> None:
        """Verify full path (e.g. 1.2.0/images/) is created locally."""
        # put a new file in the bucket
        blob_name = f"{RELEASES[0]}/images/foo.png"
        framed_bucket.blob(blob_name).upload_from_string(b"png", content_type="image/png")

        local_path = await backend._download_blob(
            bucket_name=BUCKET_NAME, blob_name=blob_name, tmp_dir=str(tmp_path)
        )

        assert (tmp_path / RELEASES[0] / "images").is_dir()
        assert local_path == os.path.join(tmp_path, blob_name)

    @pytest.mark.asyncio
    async def test_raises_when_blob_missing(
        self, backend: FramedWidgetsBackend, tmp_path: Path
    ) -> None:
        """Verify a missing blob raises, so _process_release can treat it as a failure."""
        with pytest.raises(ClientResponseError):
            await backend._download_blob(
                bucket_name=BUCKET_NAME,
                blob_name=f"{RELEASES[0]}/ope.html",
                tmp_dir=str(tmp_path),
            )


class TestUploadReleaseFile:
    """Integration tests for _upload_release_file."""

    @pytest.mark.asyncio
    async def test_happy_path(
        self, backend: FramedWidgetsBackend, framed_bucket: Bucket, tmp_path: Path
    ) -> None:
        """Verify the file lands in GCS with the expected name, content and content type."""
        local_file = tmp_path / "index.html"
        local_file.write_text("<html></html>")

        assert await backend._upload_release_file(
            local_file_path=str(local_file),
            upload_file_name="_pre_release_20261208143005/index.html",
            bucket_name=framed_bucket.name,
        )

        blob = framed_bucket.get_blob("_pre_release_20261208143005/index.html")

        assert blob is not None
        assert blob.download_as_text() == "<html></html>"
        assert blob.content_type == "text/html"


LOCAL_RELEASE = "2.0.0"
LOCAL_RELEASE_FILES = {
    "index.html": "<html></html>",
    "images/boop.png": "png",
    f"assets/app-{LOCAL_RELEASE}.js": "console.log('hi');",
}


@pytest.fixture(name="local_release_files")
def fixture_local_release_files(tmp_path: Path) -> list[str]:
    """Write a release to tmp_path/<release>/... and return the local file paths."""
    local_files: list[str] = []

    for name, contents in LOCAL_RELEASE_FILES.items():
        path = tmp_path / LOCAL_RELEASE / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents)
        local_files.append(str(path))

    return local_files


class TestUploadReleaseToHiddenFolder:
    """Tests against the _upload_release_to_hidden_folder function."""

    HIDDEN_FOLDER = "_pre_release_20261208143005"

    @pytest.mark.asyncio
    async def test_uploads_all_files_to_hidden_folder(
        self, backend: FramedWidgetsBackend, framed_bucket: Bucket, local_release_files: list[str]
    ) -> None:
        """Verify every file lands under the hidden folder with the original contents."""
        uploaded_names = await backend._upload_release_to_hidden_folder(
            widget_id="test",
            local_files=local_release_files,
            release=LOCAL_RELEASE,
            hidden_folder=self.HIDDEN_FOLDER,
            bucket_name=BUCKET_NAME,
        )

        assert uploaded_names is not None

        expected = {
            f"{self.HIDDEN_FOLDER}/{name}": contents
            for name, contents in LOCAL_RELEASE_FILES.items()
        }

        assert sorted(uploaded_names) == sorted(expected)
        assert {
            blob.name: blob.download_as_text()
            for blob in framed_bucket.list_blobs(prefix=f"{self.HIDDEN_FOLDER}/")
        } == expected

    @pytest.mark.asyncio
    async def test_sets_content_types(
        self, backend: FramedWidgetsBackend, framed_bucket: Bucket, local_release_files: list[str]
    ) -> None:
        """Verify content types are inferred from the file names."""
        uploaded_names = await backend._upload_release_to_hidden_folder(
            widget_id="test",
            local_files=local_release_files,
            release=LOCAL_RELEASE,
            hidden_folder=self.HIDDEN_FOLDER,
            bucket_name=BUCKET_NAME,
        )

        assert uploaded_names is not None

        expected_types = {"index.html": "text/html", "images/boop.png": "image/png"}

        for name in uploaded_names:
            suffix = name.split("/", 1)[1]

            if suffix in expected_types:
                blob = framed_bucket.get_blob(name)

                assert blob is not None
                assert blob.content_type == expected_types[suffix]

    @pytest.mark.asyncio
    async def test_hidden_folder_is_ignored_by_fetch(
        self, backend: FramedWidgetsBackend, local_release_files: list[str]
    ) -> None:
        """Verify an uploaded hidden release is never served as the latest release."""
        await backend._upload_release_to_hidden_folder(
            widget_id="test",
            local_files=local_release_files,
            release=LOCAL_RELEASE,
            hidden_folder=self.HIDDEN_FOLDER,
            bucket_name=BUCKET_NAME,
        )

        result = await backend.fetch()

        # 2.0.0 is higher than any fixture release, but is hidden, so 1.4.0 is still served
        assert str(result[0].url) == "https://framed.example.com/1.4.0/index.html"

    @pytest.mark.asyncio
    async def test_returns_none_when_bucket_missing(
        self, backend: FramedWidgetsBackend, local_release_files: list[str]
    ) -> None:
        """Verify a real GCS failure returns None and reports to Sentry once."""
        with patch(
            "merino.providers.widgets.iframed.backends.framed.sentry_sdk.capture_message"
        ) as mock_capture_message:
            result = await backend._upload_release_to_hidden_folder(
                widget_id="test",
                local_files=local_release_files,
                release=LOCAL_RELEASE,
                hidden_folder=self.HIDDEN_FOLDER,
                bucket_name="bucket-does-not-exist",
            )

        assert result is None

        assert [c.args[0] for c in mock_capture_message.call_args_list] == [
            "Failed to upload the widget release",
            "Failed to delete partial widget upload",
        ]


class TestPromoteHiddenReleaseToSemver:
    """Integration tests for the upload then promote flow."""

    async def _upload_proxy(
        self, backend: FramedWidgetsBackend, local_release_files: list[str]
    ) -> tuple[str, list[str]]:
        """Upload the local release to a hidden folder and return (hidden folder, uploaded names)."""
        hidden_folder = "_pre_release_20261208143005"

        uploaded_names = await backend._upload_release_to_hidden_folder(
            widget_id="test",
            local_files=local_release_files,
            release=LOCAL_RELEASE,
            hidden_folder=hidden_folder,
            bucket_name=BUCKET_NAME,
        )

        assert uploaded_names is not None

        return hidden_folder, uploaded_names

    @pytest.mark.asyncio
    async def test_files_are_moved_from_hidden_folder_to_semver_folder(
        self, backend: FramedWidgetsBackend, framed_bucket: Bucket, local_release_files: list[str]
    ) -> None:
        """Verify every file lands in the semver folder with its contents, and the hidden folder is emptied."""
        hidden_folder, uploaded_names = await self._upload_proxy(backend, local_release_files)

        assert await backend._promote_hidden_release_to_semver(
            widget_id="test",
            hidden_folder=hidden_folder,
            remote_files=uploaded_names,
            release=LOCAL_RELEASE,
            bucket_name=BUCKET_NAME,
        )

        promoted = {
            blob.name: blob.download_as_text()
            for blob in framed_bucket.list_blobs(prefix=f"{LOCAL_RELEASE}/")
        }

        assert promoted == {
            f"{LOCAL_RELEASE}/{name}": contents for name, contents in LOCAL_RELEASE_FILES.items()
        }
        assert list(framed_bucket.list_blobs(prefix=f"{hidden_folder}/")) == []

    @pytest.mark.asyncio
    async def test_failed_rename_rolls_back_release(
        self, backend: FramedWidgetsBackend, framed_bucket: Bucket, local_release_files: list[str]
    ) -> None:
        """Verify a failed rename removes the partial semver folder and the hidden folder."""
        hidden_folder, uploaded_names = await self._upload_proxy(backend, local_release_files)

        with patch(
            "merino.providers.widgets.iframed.backends.framed.sentry_sdk.capture_message"
        ) as mock_capture_message:
            result = await backend._promote_hidden_release_to_semver(
                widget_id="test",
                hidden_folder=hidden_folder,
                # the missing file makes its copy fail; the real files still copy successfully
                remote_files=[*uploaded_names, f"{hidden_folder}/does-not-exist.js"],
                release=LOCAL_RELEASE,
                bucket_name=BUCKET_NAME,
            )

        assert result is False
        assert list(framed_bucket.list_blobs(prefix=f"{LOCAL_RELEASE}/")) == []
        assert list(framed_bucket.list_blobs(prefix=f"{hidden_folder}/")) == []

        # rollback succeeded, so only the rename failure is reported
        assert [c.args[0] for c in mock_capture_message.call_args_list] == [
            "Failed to rename the widget release"
        ]


class TestDeleteRemoteFolder:
    """Integration tests for _delete_remote_folder."""

    TARGET = "2.0.0"
    # names that share the target's prefix - all of these must survive
    SIBLINGS = ["2.0.0-beta.1", "2.0.01", "2.0.0_old"]

    def _seed(self, framed_bucket: Bucket) -> None:
        """Add the target folder (with nested files) and its look-alike siblings to the bucket."""
        for name in ["index.html", "images/boop.png"]:
            framed_bucket.blob(f"{self.TARGET}/{name}").upload_from_string("...")

        for sibling in self.SIBLINGS:
            framed_bucket.blob(f"{sibling}/index.html").upload_from_string("...")

    @pytest.mark.asyncio
    async def test_deletes_only_the_target_folder(
        self, backend: FramedWidgetsBackend, framed_bucket: Bucket
    ) -> None:
        """Verify the target folder is emptied and folders sharing its prefix are untouched."""
        self._seed(framed_bucket)

        assert await backend._delete_remote_folder(
            widget_id="test", folder=self.TARGET, bucket_name=BUCKET_NAME
        )

        assert list(framed_bucket.list_blobs(prefix=f"{self.TARGET}/")) == []

        for sibling in self.SIBLINGS:
            assert framed_bucket.get_blob(f"{sibling}/index.html") is not None

    @pytest.mark.asyncio
    async def test_leaves_existing_releases_untouched(
        self, backend: FramedWidgetsBackend, framed_bucket: Bucket
    ) -> None:
        """Verify the fixture's releases and root files survive deleting another folder."""
        self._seed(framed_bucket)

        assert await backend._delete_remote_folder(
            widget_id="test", folder=self.TARGET, bucket_name=BUCKET_NAME
        )

        for release in RELEASES:
            assert framed_bucket.get_blob(f"{release}/index.html") is not None

        for file, _ in FILES_TO_IGNORE:
            assert framed_bucket.get_blob(file) is not None

    @pytest.mark.asyncio
    async def test_deletes_deeply_nested_files(
        self, backend: FramedWidgetsBackend, framed_bucket: Bucket
    ) -> None:
        """Verify files at every nesting level under the folder are deleted."""
        nested = [
            f"{self.TARGET}/index.html",
            f"{self.TARGET}/images/boop.png",
            f"{self.TARGET}/assets/js/vendor/app.js",
        ]

        for name in nested:
            framed_bucket.blob(name).upload_from_string("...")

        assert await backend._delete_remote_folder(
            widget_id="test", folder=self.TARGET, bucket_name=BUCKET_NAME
        )

        for name in nested:
            assert framed_bucket.get_blob(name) is None

    @pytest.mark.asyncio
    async def test_returns_true_for_folder_that_does_not_exist(
        self, backend: FramedWidgetsBackend
    ) -> None:
        """Verify deleting a folder with no files succeeds without error."""
        assert await backend._delete_remote_folder(
            widget_id="test", folder="_pre_release_does_not_exist", bucket_name=BUCKET_NAME
        )

    @pytest.mark.asyncio
    async def test_returns_false_when_bucket_missing(
        self, backend: FramedWidgetsBackend, caplog: LogCaptureFixture
    ) -> None:
        """Verify a real listing failure returns False and logs a warning instead of raising."""
        caplog.set_level(logging.WARNING)

        assert not await backend._delete_remote_folder(
            widget_id="test", folder=self.TARGET, bucket_name="bucket-does-not-exist"
        )

        assert any("Failed to list files" in r.message for r in caplog.records)


class TestRenameReleaseFile:
    """Integration tests for _rename_release_file."""

    ORIGINAL = "_pre_release_20261208143005/images/boop.png"
    NEW = "2.0.0/images/boop.png"

    @pytest.mark.asyncio
    async def test_copies_contents_and_content_type(
        self, backend: FramedWidgetsBackend, framed_bucket: Bucket
    ) -> None:
        """Verify the destination has the same contents and content type as the source."""
        framed_bucket.blob(self.ORIGINAL).upload_from_string(b"png", content_type="image/png")

        assert await backend._rename_release_file(
            original_file_name=self.ORIGINAL,
            new_file_name=self.NEW,
            bucket_name=BUCKET_NAME,
        )

        blob = framed_bucket.get_blob(self.NEW)

        assert blob is not None
        assert blob.download_as_bytes() == b"png"
        assert blob.content_type == "image/png"

    @pytest.mark.asyncio
    async def test_returns_false_when_source_missing(self, backend: FramedWidgetsBackend) -> None:
        """Verify a copy from a file that doesn't exist returns False instead of raising."""
        assert not await backend._rename_release_file(
            original_file_name="_pre_release_x/does-not-exist.js",
            new_file_name="2.0.0/does-not-exist.js",
            bucket_name=BUCKET_NAME,
        )
