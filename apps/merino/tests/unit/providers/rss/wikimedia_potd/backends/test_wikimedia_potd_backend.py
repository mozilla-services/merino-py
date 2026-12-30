# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

"""Unit tests for the Wikimedia Picture of the Day backend."""

import json
import logging
from datetime import date
from io import BytesIO
from pathlib import Path

import pytest
import freezegun
from typing import cast
from unittest.mock import AsyncMock, MagicMock
from PIL import Image as PILImage
from pydantic import HttpUrl
from httpx import AsyncClient, HTTPError, ReadTimeout, Request, Response
from pytest_mock import MockerFixture

from merino.configs import settings
from merino.providers.rss.wikimedia_potd.backends.protocol import (
    PictureOfTheDay,
    PictureOfTheDayBase,
    WikimediaPotdError,
)
from merino.utils.gcs.gcs_uploader import GcsUploader
from merino.utils.wikipedia import WIKIMEDIA_REQUEST_HEADERS
from merino.providers.rss.wikimedia_potd.backends.wikimedia_potd import (
    WikimediaPictureOfTheDayBackend,
)
from merino.utils.gcs.models import Image

FEED_URL = "https://example.com/feed"
COMMONS_API_URL = "https://commons.example.com/w/api.php"


def make_jpeg_image(width: int = 40, height: int = 20) -> Image:
    """Return an Image holding valid JPEG content, so it survives hi-res processing."""
    buffer = BytesIO()
    with PILImage.new("RGB", (width, height)) as img:
        img.save(buffer, format="JPEG")

    return Image(content=buffer.getvalue(), content_type="image/jpeg")


# The sample response is stored verbatim as JSON so the fixture matches the Featured API payload.
TEST_FEATURED_JSON = Path(
    "apps/merino/tests/data/rss/wikimedia_potd/potd_featured.json"
).read_text(encoding="utf-8")

# A well-formed JSON response that is missing the "image" object, so parse_potd raises.
TEST_FEATURED_JSON_NO_IMAGE = "{}"


@pytest.fixture(name="gcs_uploader_mock")
def fixture_gcs_uploader_mock() -> GcsUploader:
    """Return a mock GcsUploader."""
    return MagicMock(spec=GcsUploader)


@pytest.fixture(name="backend")
def fixture_backend(
    statsd_mock, mocker: MockerFixture, gcs_uploader_mock
) -> WikimediaPictureOfTheDayBackend:
    """Return a WikimediaPictureOfTheDayBackend instance for testing."""
    return WikimediaPictureOfTheDayBackend(
        metrics_client=statsd_mock,
        http_client=mocker.AsyncMock(spec=AsyncClient),
        featured_api_base=FEED_URL,
        commons_api_url=COMMONS_API_URL,
        gcs_uploader=gcs_uploader_mock,
    )


@pytest.fixture(name="yesterdays_potd")
def fixture_yesterdays_potd() -> PictureOfTheDay:
    """Return the manifest published the day before the frozen 2026-06-24 upload date."""
    return PictureOfTheDay(
        title="Wikimedia Commons Picture of the Day for June 23",
        description="Yesterday's description",
        published_date="2026-06-23",
        thumbnail_image_url=HttpUrl("https://cdn/wikimedia_potd/2026-06-23/thumbnail.jpeg"),
        high_res_image_url=HttpUrl("https://cdn/wikimedia_potd/2026-06-23/hi_res.webp"),
        localized_descriptions={"de": "Gestriger deutscher Text"},
    )


@pytest.fixture(name="potd")
def fixture_potd() -> PictureOfTheDay:
    """Return a test PictureOfTheDay object."""
    return PictureOfTheDay(
        title="Test Potd",
        description="Test potd description",
        published_date="2026-06-07",
        thumbnail_image_url=HttpUrl("https://www.test-image.com/image.jpeg"),
        high_res_image_url=HttpUrl("https://www.test-image.com/image.jpeg"),
    )


class TestDownloadAndUploadPotdImagesMethod:
    """Tests for download_and_upload_potd_images method."""

    @pytest.mark.asyncio
    @freezegun.freeze_time("2026-06-24")
    async def test_download_and_upload_potd_images_returns_two_urls_when_successful(
        self, backend, potd, mocker: MockerFixture
    ) -> None:
        """Test that download_and_upload_potd_images method returns two urls when successful."""
        test_image = make_jpeg_image()

        client_mock: AsyncMock = cast(AsyncMock, backend.http_client)

        # mock the first download request response
        client_mock.get.side_effect = [
            Response(
                status_code=200,
                content=test_image.content,
                request=Request(method="GET", url=str(potd.thumbnail_image_url)),
                headers={"content-type": test_image.content_type},
            ),
            # mock the second download request response
            Response(
                status_code=200,
                content=test_image.content,
                request=Request(method="GET", url=str(potd.high_res_image_url)),
                headers={"content-type": test_image.content_type},
            ),
        ]

        expected_uploaded_url = HttpUrl("https://www.uploaded-test-image.com/image.jpeg")

        mocker.patch.object(backend, "upload_potd_image").return_value = expected_uploaded_url

        result = await backend.download_and_upload_potd_images(potd)

        assert result is not None
        thumbnail_url, hires_url = result

        assert thumbnail_url == expected_uploaded_url
        assert hires_url == expected_uploaded_url

    @pytest.mark.asyncio
    @freezegun.freeze_time("2026-06-24")
    async def test_download_and_upload_potd_images_processes_hi_res_but_not_thumbnail(
        self, backend, potd, mocker: MockerFixture
    ) -> None:
        """Uploads the hi-res image re-encoded as WebP and the thumbnail unmodified."""
        test_image = make_jpeg_image()

        client_mock: AsyncMock = cast(AsyncMock, backend.http_client)
        client_mock.get.side_effect = [
            Response(
                status_code=200,
                content=test_image.content,
                request=Request(method="GET", url=str(potd.thumbnail_image_url)),
                headers={"content-type": test_image.content_type},
            ),
            Response(
                status_code=200,
                content=test_image.content,
                request=Request(method="GET", url=str(potd.high_res_image_url)),
                headers={"content-type": test_image.content_type},
            ),
        ]

        upload_mock = mocker.patch.object(backend, "upload_potd_image")
        upload_mock.return_value = HttpUrl("https://www.uploaded-test-image.com/image.webp")

        await backend.download_and_upload_potd_images(potd)

        thumbnail_call, hi_res_call = upload_mock.call_args_list
        assert thumbnail_call.kwargs["image"].content_type == "image/jpeg"
        assert thumbnail_call.kwargs["image"].content == test_image.content
        assert hi_res_call.kwargs["image"].content_type == "image/webp"

    @pytest.mark.asyncio
    @freezegun.freeze_time("2026-06-24")
    async def test_download_and_upload_potd_images_raises_when_hi_res_is_not_decodable(
        self, backend, potd, mocker: MockerFixture
    ) -> None:
        """Propagates WikimediaPotdError when the hi-res image cannot be processed."""
        client_mock: AsyncMock = cast(AsyncMock, backend.http_client)
        client_mock.get.return_value = Response(
            status_code=200,
            content=b"not an image",
            request=Request(method="GET", url=str(potd.high_res_image_url)),
            headers={"content-type": "image/jpeg"},
        )

        upload_mock = mocker.patch.object(backend, "upload_potd_image")

        with pytest.raises(WikimediaPotdError):
            await backend.download_and_upload_potd_images(potd)

        upload_mock.assert_not_called()

    @pytest.mark.asyncio
    @freezegun.freeze_time("2026-06-24")
    async def test_download_and_upload_potd_images_propagates_error_when_one_download_call_fails(
        self, backend, potd, mocker: MockerFixture
    ) -> None:
        """Propagates the HTTP error when one of the image download requests fails."""
        test_image = Image(content=b"255", content_type="Image/jpeg")

        client_mock: AsyncMock = cast(AsyncMock, backend.http_client)

        # mock the first download request response
        client_mock.get.side_effect = [
            Response(
                status_code=200,
                content=test_image.content,
                request=Request(method="GET", url=str(potd.thumbnail_image_url)),
                headers={"content-type": test_image.content_type},
            ),
            # mock the second download request to return a 500 error on every attempt
            *[
                Response(
                    status_code=500,
                    content=None,
                    request=Request(method="GET", url=str(potd.high_res_image_url)),
                )
            ]
            * settings.rss_providers.wikimedia_potd.retry_count,
        ]

        with pytest.raises(HTTPError):
            await backend.download_and_upload_potd_images(potd)

    @pytest.mark.asyncio
    async def test_download_and_upload_potd_images_propagates_error_when_download_image_raises(
        self, backend, potd, mocker: MockerFixture
    ) -> None:
        """Propagates the error raised by download_potd_image."""
        mocker.patch.object(backend, "download_potd_image").side_effect = WikimediaPotdError(
            "download failed"
        )

        with pytest.raises(WikimediaPotdError):
            await backend.download_and_upload_potd_images(potd)

    @pytest.mark.asyncio
    async def test_download_and_upload_potd_images_propagates_error_when_upload_image_raises(
        self, backend, potd, mocker: MockerFixture
    ) -> None:
        """Propagates the error raised by upload_potd_image."""
        mocker.patch.object(backend, "download_potd_image").return_value = make_jpeg_image()
        mocker.patch.object(backend, "upload_potd_image").side_effect = WikimediaPotdError(
            "upload failed"
        )

        with pytest.raises(WikimediaPotdError):
            await backend.download_and_upload_potd_images(potd)


class TestOrchestratePictureOfTheDayUpload:
    """Tests for orchestrate_picture_of_the_day_upload method."""

    @pytest.fixture(autouse=True)
    def fixture_not_already_uploaded(self, backend, mocker: MockerFixture) -> None:
        """Force the already-uploaded probe to miss so these tests run the full pipeline.

        `gcs_uploader_mock` is a MagicMock, so its `get_file_by_name` returns a truthy mock by
        default (the upload methods rely on that for their read-back verification) and the
        orchestrator would otherwise take its early-exit path in every test here.
        """
        mocker.patch.object(backend, "is_potd_uploaded_for_today", return_value=False)

    @freezegun.freeze_time("2026-06-24")
    @pytest.mark.asyncio
    async def test_upload_picture_of_the_day_skips_when_already_uploaded_today(
        self, backend, gcs_uploader_mock, mocker: MockerFixture
    ) -> None:
        """Returns True without doing any work when today's manifest is already in the bucket."""
        mocker.patch.object(backend, "is_potd_uploaded_for_today", return_value=True)

        client_mock: AsyncMock = cast(AsyncMock, backend.http_client)

        result = await backend.upload_picture_of_the_day()

        assert result is True
        # no upstream requests and no writes to the bucket
        client_mock.get.assert_not_called()
        gcs_uploader_mock.upload_image.assert_not_called()
        gcs_uploader_mock.upload_content.assert_not_called()

    @pytest.mark.asyncio
    async def test_upload_picture_of_the_day_returns_false_when_no_feed_is_fetched(
        self, backend
    ) -> None:
        """Returns False when the fetch fails with a non-2xx status."""
        client_mock: AsyncMock = cast(AsyncMock, backend.http_client)

        # mocking http client to respond with a server error
        client_mock.get.return_value = Response(
            status_code=500,
            content=None,
            request=Request(method="GET", url=FEED_URL),
        )

        result = await backend.upload_picture_of_the_day()
        assert result is False

    @pytest.mark.asyncio
    async def test_upload_picture_of_the_day_returns_false_when_parsing_fails(
        self, backend
    ) -> None:
        """Returns False when parsing fails on a response missing the image object."""
        client_mock: AsyncMock = cast(AsyncMock, backend.http_client)

        # mocking http client to respond with json that has no image object
        client_mock.get.return_value = Response(
            status_code=200,
            content=TEST_FEATURED_JSON_NO_IMAGE,
            request=Request(method="GET", url=FEED_URL),
        )

        result = await backend.upload_picture_of_the_day()
        assert result is False

    @freezegun.freeze_time("2026-06-24")
    @pytest.mark.asyncio
    async def test_upload_picture_of_the_day_returns_false_when_downloading_image_fails(
        self, backend, mocker: MockerFixture
    ) -> None:
        """Returns False when downloading an image raises, caught at the orchestrator boundary."""
        client_mock: AsyncMock = cast(AsyncMock, backend.http_client)
        client_mock.get.return_value = Response(
            status_code=200,
            content=TEST_FEATURED_JSON,
            request=Request(method="GET", url=FEED_URL),
        )

        # mocking download_potd_image method to raise
        mocker.patch.object(backend, "download_potd_image").side_effect = WikimediaPotdError(
            "download failed"
        )

        result = await backend.upload_picture_of_the_day()
        assert result is False

    @freezegun.freeze_time("2026-06-24")
    @pytest.mark.asyncio
    async def test_upload_picture_of_the_day_returns_false_when_uploading_image_fails(
        self, backend, mocker: MockerFixture
    ) -> None:
        """Returns False when uploading an image raises, caught at the orchestrator boundary."""
        client_mock: AsyncMock = cast(AsyncMock, backend.http_client)
        client_mock.get.return_value = Response(
            status_code=200,
            content=TEST_FEATURED_JSON,
            request=Request(method="GET", url=FEED_URL),
        )

        # mocking download method to return a valid value but raise on the upload method
        mocker.patch.object(backend, "download_potd_image").return_value = make_jpeg_image()
        mocker.patch.object(backend, "upload_potd_image").side_effect = WikimediaPotdError(
            "upload failed"
        )

        result = await backend.upload_picture_of_the_day()
        assert result is False

    @freezegun.freeze_time("2026-09-11")
    @pytest.mark.asyncio
    async def test_upload_picture_of_the_day_uses_the_curated_date_for_wikimedia_calls(
        self, backend, gcs_uploader_mock, mocker: MockerFixture
    ) -> None:
        """Queries Wikimedia for the curated date while publishing under today's date."""
        client_mock: AsyncMock = cast(AsyncMock, backend.http_client)
        client_mock.get.return_value = Response(
            status_code=200,
            content=TEST_FEATURED_JSON,
            request=Request(method="GET", url=FEED_URL),
        )
        discover_languages_mock = mocker.patch.object(
            backend, "discover_languages", return_value=set()
        )
        mocker.patch.object(backend, "download_and_upload_potd_images").return_value = (
            HttpUrl("https://cdn.example.com/thumbnail.jpeg"),
            HttpUrl("https://cdn.example.com/hi_res.webp"),
        )

        result = await backend.upload_picture_of_the_day()

        assert result is True
        # 2026-09-11 is curated to the 2025-01-04 Wikimedia picture
        discover_languages_mock.assert_awaited_once_with("2025-01-04")
        client_mock.get.assert_awaited_once_with(
            f"{FEED_URL}/en/featured/2025/01/04", headers=WIKIMEDIA_REQUEST_HEADERS
        )

        # the manifest is still published for, and stored under, today's date
        upload_kwargs = gcs_uploader_mock.upload_content.call_args.kwargs
        assert upload_kwargs["destination_name"] == "wikimedia_potd/2026-09-11/potd.json"
        assert json.loads(upload_kwargs["content"])["published_date"] == "2026-09-11"


class TestUploadPictureOfTheDayAttachesPreviousDay:
    """Tests that the uploaded manifest carries the previous day's picture."""

    @staticmethod
    def _mock_upload_dependencies(backend, mocker: MockerFixture):
        """Stub out the Featured API fetch and image upload, returning the manifest upload mock."""
        # skip the already-uploaded early exit, which the MagicMock gcs uploader would trigger
        mocker.patch.object(backend, "is_potd_uploaded_for_today", return_value=False)
        client_mock: AsyncMock = cast(AsyncMock, backend.http_client)
        client_mock.get.return_value = Response(
            status_code=200,
            content=TEST_FEATURED_JSON,
            request=Request(method="GET", url=FEED_URL),
        )
        mocker.patch.object(
            backend,
            "download_and_upload_potd_images",
            return_value=(
                HttpUrl("https://cdn/wikimedia_potd/2026-06-24/thumbnail.jpeg"),
                HttpUrl("https://cdn/wikimedia_potd/2026-06-24/hi_res.webp"),
            ),
        )
        return mocker.patch.object(backend, "upload_potd_manifest")

    @freezegun.freeze_time("2026-06-24")
    @pytest.mark.asyncio
    async def test_upload_picture_of_the_day_embeds_the_previous_days_manifest(
        self, backend, yesterdays_potd: PictureOfTheDay, mocker: MockerFixture
    ) -> None:
        """Fetches the previous calendar day's manifest and embeds it under `previous`."""
        manifest_mock = self._mock_upload_dependencies(backend, mocker)
        fetch_mock = mocker.patch.object(
            backend, "fetch_potd_from_gcs_bucket", return_value=yesterdays_potd
        )

        result = await backend.upload_picture_of_the_day()
        assert result is True

        # only the previous calendar day is looked up, no walking further back
        fetch_mock.assert_called_once_with(date(2026, 6, 23))

        uploaded: PictureOfTheDay = manifest_mock.call_args.args[0]
        assert uploaded.published_date == "2026-06-24"
        assert uploaded.previous is not None
        assert uploaded.previous.published_date == "2026-06-23"
        assert str(uploaded.previous.high_res_image_url) == (
            "https://cdn/wikimedia_potd/2026-06-23/hi_res.webp"
        )
        # the localization map rides along so `previous.description` can be localized on serve
        assert uploaded.previous.localized_descriptions == {"de": "Gestriger deutscher Text"}

    @freezegun.freeze_time("2026-06-24")
    @pytest.mark.asyncio
    async def test_upload_picture_of_the_day_leaves_previous_unset_when_yesterday_has_no_manifest(
        self, backend, mocker: MockerFixture
    ) -> None:
        """Publishes with `previous` unset when yesterday's job never uploaded a manifest."""
        manifest_mock = self._mock_upload_dependencies(backend, mocker)
        mocker.patch.object(backend, "fetch_potd_from_gcs_bucket", return_value=None)

        result = await backend.upload_picture_of_the_day()

        # a missing previous day never fails today's upload
        assert result is True
        assert manifest_mock.call_args.args[0].previous is None

    @freezegun.freeze_time("2026-06-24")
    @pytest.mark.asyncio
    async def test_upload_picture_of_the_day_does_not_chain_past_the_previous_day(
        self, backend, yesterdays_potd: PictureOfTheDay, mocker: MockerFixture
    ) -> None:
        """Drops the previous day's own `previous`, keeping the manifest one day deep."""
        manifest_mock = self._mock_upload_dependencies(backend, mocker)
        mocker.patch.object(
            backend,
            "fetch_potd_from_gcs_bucket",
            return_value=yesterdays_potd.model_copy(
                update={
                    "previous": PictureOfTheDayBase(
                        title="Wikimedia Commons Picture of the Day for June 22",
                        description="Two days ago",
                        published_date="2026-06-22",
                        thumbnail_image_url=HttpUrl("https://cdn/t.jpeg"),
                        high_res_image_url=HttpUrl("https://cdn/h.webp"),
                    )
                }
            ),
        )

        result = await backend.upload_picture_of_the_day()
        assert result is True

        uploaded: PictureOfTheDay = manifest_mock.call_args.args[0]
        assert uploaded.previous is not None
        assert uploaded.previous.published_date == "2026-06-23"
        assert "previous" not in uploaded.previous.model_dump()


class TestFetchPotdFromGcsBucketMethod:
    """Tests for the date addressing of fetch_potd_from_gcs_bucket."""

    @staticmethod
    def _mock_blob(backend, potd: PictureOfTheDay) -> None:
        """Make the bucket return `potd` as the manifest for whichever blob is requested."""
        blob = MagicMock()
        blob.download_as_text.return_value = potd.model_dump_json()
        backend.gcs_uploader.get_file_by_name.return_value = blob

    @freezegun.freeze_time("2026-06-24")
    def test_fetch_potd_from_gcs_bucket_reads_todays_path_by_default(
        self, backend, potd: PictureOfTheDay
    ) -> None:
        """Reads today's manifest when no date is given, as the serving path does."""
        self._mock_blob(backend, potd)

        result = backend.fetch_potd_from_gcs_bucket()

        backend.gcs_uploader.get_file_by_name.assert_called_once_with(
            "wikimedia_potd/2026-06-24/potd.json"
        )
        assert result == potd

    @freezegun.freeze_time("2026-06-24")
    def test_fetch_potd_from_gcs_bucket_reads_the_given_dates_path(
        self, backend, yesterdays_potd: PictureOfTheDay
    ) -> None:
        """Reads the given day's manifest, which is how the job picks up the previous day."""
        self._mock_blob(backend, yesterdays_potd)

        # fetch yesterday's potd
        result = backend.fetch_potd_from_gcs_bucket(date(2026, 6, 23))

        backend.gcs_uploader.get_file_by_name.assert_called_once_with(
            "wikimedia_potd/2026-06-23/potd.json"
        )
        assert result == yesterdays_potd

    @freezegun.freeze_time("2026-06-24")
    def test_fetch_potd_from_gcs_bucket_returns_none_when_the_day_has_no_manifest(
        self, backend
    ) -> None:
        """Returns None when the day's blob is absent, which the job reports as no `previous`."""
        backend.gcs_uploader.get_file_by_name.return_value = None

        assert backend.fetch_potd_from_gcs_bucket(date(2026, 6, 23)) is None


class TestFetchPictureOfTheDayMethod:
    """Tests for fetch_picture_of_the_day method."""

    @pytest.mark.asyncio
    @freezegun.freeze_time("2026-06-24")
    async def test_fetch_potd_returns_json_on_success(
        self,
        backend: WikimediaPictureOfTheDayBackend,
    ) -> None:
        """Returns the parsed JSON dict and requests the dated Featured API url."""
        client_mock: AsyncMock = cast(AsyncMock, backend.http_client)
        client_mock.get.return_value = Response(
            status_code=200,
            content=TEST_FEATURED_JSON.encode(),
            request=Request(method="GET", url=FEED_URL),
        )

        result = await backend.fetch_picture_of_the_day("en")

        assert result is not None
        assert result["image"]["title"] == "File:Milky Way over Sagittarius.jpg"
        client_mock.get.assert_called_once_with(
            f"{FEED_URL}/en/featured/2026/06/24", headers=WIKIMEDIA_REQUEST_HEADERS
        )

    @pytest.mark.asyncio
    @freezegun.freeze_time("2026-09-11")
    async def test_fetch_potd_requests_the_curated_date_url(
        self,
        backend: WikimediaPictureOfTheDayBackend,
    ) -> None:
        """Requests the curated picture's Featured API url, not today's."""
        client_mock: AsyncMock = cast(AsyncMock, backend.http_client)
        client_mock.get.return_value = Response(
            status_code=200,
            content=TEST_FEATURED_JSON.encode(),
            request=Request(method="GET", url=FEED_URL),
        )

        await backend.fetch_picture_of_the_day("en")

        # 2026-09-11 is curated to the 2025-01-04 Wikimedia picture
        client_mock.get.assert_called_once_with(
            f"{FEED_URL}/en/featured/2025/01/04", headers=WIKIMEDIA_REQUEST_HEADERS
        )

    @pytest.mark.asyncio
    async def test_fetch_potd_raises_for_empty_content(
        self,
        backend: WikimediaPictureOfTheDayBackend,
    ) -> None:
        """Raises WikimediaPotdError when the HTTP response body is empty."""
        client_mock: AsyncMock = cast(AsyncMock, backend.http_client)
        client_mock.get.return_value = Response(
            status_code=200,
            content=b"",
            request=Request(method="GET", url=FEED_URL),
        )

        with pytest.raises(WikimediaPotdError):
            await backend.fetch_picture_of_the_day("en")

    @pytest.mark.asyncio
    async def test_fetch_potd_propagates_http_error(
        self,
        backend: WikimediaPictureOfTheDayBackend,
    ) -> None:
        """Propagates the HTTP error when the request fails with a non-2xx status."""
        client_mock: AsyncMock = cast(AsyncMock, backend.http_client)
        client_mock.get.return_value = Response(
            status_code=500,
            request=Request(method="GET", url=FEED_URL),
        )

        with pytest.raises(HTTPError):
            await backend.fetch_picture_of_the_day("en")


class TestDiscoverLanguages:
    """Tests for the discover_languages method."""

    @pytest.mark.asyncio
    async def test_discover_languages_parses_commons_subpages_for_a_given_date(
        self, backend: WikimediaPictureOfTheDayBackend
    ) -> None:
        """Parses language codes from Commons subpages for a given date."""
        commons_json = {
            "query": {
                "allpages": [
                    {"title": "Template:Potd/2026-06-24"},
                    {"title": "Template:Potd/2026-06-24 (de)"},
                    {"title": "Template:Potd/2026-06-24 (es)"},
                ]
            }
        }
        client_mock: AsyncMock = cast(AsyncMock, backend.http_client)
        client_mock.get.return_value = Response(
            status_code=200,
            json=commons_json,
            request=Request(method="GET", url=COMMONS_API_URL),
        )

        result = await backend.discover_languages("2026-06-24")

        assert result == {"de", "es"}

    @pytest.mark.asyncio
    async def test_discover_languages_excludes_en(
        self, backend: WikimediaPictureOfTheDayBackend
    ) -> None:
        """Excludes "en" from the discovered set since it is already the default description."""
        commons_json = {
            "query": {
                "allpages": [
                    {"title": "Template:Potd/2026-06-24 (en)"},
                    {"title": "Template:Potd/2026-06-24 (de)"},
                ]
            }
        }
        client_mock: AsyncMock = cast(AsyncMock, backend.http_client)
        client_mock.get.return_value = Response(
            status_code=200,
            json=commons_json,
            request=Request(method="GET", url=COMMONS_API_URL),
        )

        result = await backend.discover_languages("2026-06-24")

        assert result == {"de"}

    @pytest.mark.asyncio
    async def test_discover_languages_returns_empty_set_on_error(
        self, backend: WikimediaPictureOfTheDayBackend
    ) -> None:
        """Returns an empty set when the Commons request fails."""
        client_mock: AsyncMock = cast(AsyncMock, backend.http_client)
        client_mock.get.side_effect = HTTPError("commons down")

        result = await backend.discover_languages("2026-06-24")

        assert result == set()


class TestFetchLocalizedDescriptions:
    """Tests for the fetch_localized_descriptions method."""

    @pytest.mark.asyncio
    async def test_only_returns_de_localized_description(
        self, backend: WikimediaPictureOfTheDayBackend
    ) -> None:
        """Keeps a genuinely localized description (de) and drops the English fallback (fr)."""
        de_data = {"image": {"description": {"lang": "de", "text": "Deutscher Text"}}}
        # fr has no authored description, so the API returns the English fallback.
        fr_fallback = {"image": {"description": {"lang": "en", "text": "English text"}}}

        client_mock: AsyncMock = cast(AsyncMock, backend.http_client)
        client_mock.get.side_effect = [
            Response(status_code=200, json=de_data, request=Request(method="GET", url=FEED_URL)),
            Response(
                status_code=200, json=fr_fallback, request=Request(method="GET", url=FEED_URL)
            ),
        ]

        result = await backend.fetch_localized_descriptions({"de", "fr"})

        # de is kept; the fr response came back as an "en" fallback, so it is dropped
        assert result == {"de": "Deutscher Text"}

    @pytest.mark.asyncio
    async def test_skips_language_when_fetch_raises(
        self, backend: WikimediaPictureOfTheDayBackend
    ) -> None:
        """Skips a language whose fetch raises, keeping the rest of the dict intact."""
        client_mock: AsyncMock = cast(AsyncMock, backend.http_client)
        client_mock.get.side_effect = HTTPError("Unexpected error")

        result = await backend.fetch_localized_descriptions({"de"})

        assert result == {}

    @pytest.mark.asyncio
    async def test_drops_language_with_empty_description_text(
        self, backend: WikimediaPictureOfTheDayBackend
    ) -> None:
        """Does not store a language whose description text is empty."""
        de_empty = {"image": {"description": {"lang": "de", "text": ""}}}

        client_mock: AsyncMock = cast(AsyncMock, backend.http_client)
        client_mock.get.return_value = Response(
            status_code=200, json=de_empty, request=Request(method="GET", url=FEED_URL)
        )

        result = await backend.fetch_localized_descriptions({"de"})

        assert result == {}

    @pytest.mark.asyncio
    @freezegun.freeze_time("2026-06-24")
    async def test_fetch_potd_retries_transient_error_then_succeeds(
        self,
        backend: WikimediaPictureOfTheDayBackend,
    ) -> None:
        """Retries a transient read timeout and returns the response once the fetch succeeds."""
        client_mock: AsyncMock = cast(AsyncMock, backend.http_client)
        client_mock.get.side_effect = [
            ReadTimeout("transient"),
            ReadTimeout("transient"),
            Response(
                status_code=200,
                content=TEST_FEATURED_JSON.encode(),
                request=Request(method="GET", url=FEED_URL),
            ),
        ]

        result = await backend.fetch_picture_of_the_day("en")

        assert result["image"]["title"] == "File:Milky Way over Sagittarius.jpg"
        assert client_mock.get.call_count == 3

    @pytest.mark.asyncio
    @freezegun.freeze_time("2026-06-24")
    async def test_fetch_potd_reraises_after_exhausting_retries(
        self,
        backend: WikimediaPictureOfTheDayBackend,
    ) -> None:
        """Reraises the underlying error after exhausting the configured attempts."""
        client_mock: AsyncMock = cast(AsyncMock, backend.http_client)
        client_mock.get.side_effect = ReadTimeout("always down")

        with pytest.raises(ReadTimeout):
            await backend.fetch_picture_of_the_day("en")

        assert client_mock.get.call_count == settings.rss_providers.wikimedia_potd.retry_count


class TestGcsUploadVerification:
    """Tests that a swallowed GCS write is surfaced as a WikimediaPotdError.

    GcsUploader.upload_content logs and swallows storage errors, so the POTD backend
    verifies the object actually landed in the bucket after uploading.
    """

    def test_upload_potd_image_raises_when_object_not_in_bucket(
        self, backend: WikimediaPictureOfTheDayBackend
    ) -> None:
        """Raises when the image is absent from the bucket after a (swallowed) failed upload."""
        # upload_image still returns a public url even though the write failed and was swallowed.
        backend.gcs_uploader.upload_image.return_value = (  # type: ignore[attr-defined]
            "https://cdn/wikimedia_potd/image.png"
        )
        # the object is not actually present in the bucket.
        backend.gcs_uploader.get_file_by_name.return_value = None  # type: ignore[attr-defined]

        with pytest.raises(WikimediaPotdError):
            backend.upload_potd_image(
                image=Image(content=b"255", content_type="image/png"), is_thumbnail=True
            )

    def test_upload_potd_image_forwards_cache_control_to_uploader(
        self, backend: WikimediaPictureOfTheDayBackend
    ) -> None:
        """Forwards the configured cache_control setting to gcs_uploader.upload_image."""
        backend.gcs_uploader.upload_image.return_value = (  # type: ignore[attr-defined]
            "https://cdn/wikimedia_potd/image.png"
        )
        # the object is present in the bucket so the upload does not raise.
        backend.gcs_uploader.get_file_by_name.return_value = MagicMock()  # type: ignore[attr-defined]

        backend.upload_potd_image(
            image=Image(content=b"255", content_type="image/png"), is_thumbnail=True
        )

        _, kwargs = backend.gcs_uploader.upload_image.call_args  # type: ignore[attr-defined]
        assert kwargs["cache_control"] == settings.rss_providers.wikimedia_potd.cache_control

    def test_upload_potd_manifest_raises_when_object_not_in_bucket(
        self, backend: WikimediaPictureOfTheDayBackend, potd: PictureOfTheDay
    ) -> None:
        """Raises when the manifest is absent from the bucket after a (swallowed) failed upload."""
        # the object is not actually present in the bucket after the (swallowed) failed upload.
        backend.gcs_uploader.get_file_by_name.return_value = None  # type: ignore[attr-defined]

        with pytest.raises(WikimediaPotdError):
            backend.upload_potd_manifest(potd)


class TestIsPotdUploadedForTodayMethod:
    """Tests for is_potd_uploaded_for_today method."""

    @freezegun.freeze_time("2026-06-24")
    def test_is_potd_uploaded_for_today_returns_true_when_manifest_exists(
        self, backend, gcs_uploader_mock
    ) -> None:
        """Returns True and probes today's manifest path when the object is in the bucket."""
        gcs_uploader_mock.get_file_by_name.return_value = MagicMock()

        assert backend.is_potd_uploaded_for_today() is True
        gcs_uploader_mock.get_file_by_name.assert_called_once_with(
            "wikimedia_potd/2026-06-24/potd.json"
        )

    @freezegun.freeze_time("2026-06-24")
    def test_is_potd_uploaded_for_today_returns_false_when_manifest_is_absent(
        self, backend, gcs_uploader_mock
    ) -> None:
        """Returns False when today's manifest has not been uploaded yet."""
        gcs_uploader_mock.get_file_by_name.return_value = None

        assert backend.is_potd_uploaded_for_today() is False

    @freezegun.freeze_time("2026-06-24")
    def test_is_potd_uploaded_for_today_returns_false_and_logs_when_probe_raises(
        self, backend, gcs_uploader_mock, caplog, filter_caplog
    ) -> None:
        """Degrades to False with a warning when the storage probe fails."""
        caplog.set_level(logging.WARNING)

        gcs_uploader_mock.get_file_by_name.side_effect = Exception("gcs is down")

        assert backend.is_potd_uploaded_for_today() is False

        records = filter_caplog(
            caplog.records, "merino.providers.rss.wikimedia_potd.backends.wikimedia_potd"
        )
        assert len(records) == 1
        assert records[0].message == "Failed to check whether today's POTD manifest exists"
