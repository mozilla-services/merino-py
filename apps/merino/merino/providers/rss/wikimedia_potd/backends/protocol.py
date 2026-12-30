"""Protocol for Wikimedia Picture of the Day provider backends."""

from datetime import date
from typing import Protocol
from pydantic import BaseModel, Field, HttpUrl
from merino.exceptions import BackendError
from merino.utils.gcs.models import Image


class WikimediaPotdError(BackendError):
    """Error raised by the Wikimedia POTD backend when the picture of the day cannot be produced."""


class PictureOfTheDayBase(BaseModel):
    """Model for a single day's Wikimedia Picture of the Day."""

    title: str = Field(description="Title of the picture of the day.")
    thumbnail_image_url: HttpUrl = Field(
        description="Thumbnail URL of the picture of the day image."
    )
    high_res_image_url: HttpUrl = Field(
        description="High resolution URL of the picture of the day image."
    )
    published_date: str = Field(description="Date when the image was published.")
    description: str = Field(
        description="Description of the image in the default (en) or the requested language."
    )
    localized_descriptions: dict[str, str] = Field(
        default_factory=dict,
        description=(
            "Localized descriptions keyed by language code (e.g. 'de', 'es'). Server-side "
            "NOTE: only used to localize `description` for the client's Accept-Language and is "
            "omitted from the API response."
        ),
    )
    author: str = Field(default="", description="Name of the image's artist.")
    file_page: HttpUrl | None = Field(default=None, description="Commons file page URL.")
    license_label: str = Field(default="", description="License type, e.g. 'CC BY-SA 4.0'.")
    license_link: HttpUrl | None = Field(default=None, description="License URL.")


class PictureOfTheDay(PictureOfTheDayBase):
    """The picture of the day served to clients, with the previous day's picture attached."""

    previous: PictureOfTheDayBase | None = Field(
        default=None,
        description=(
            "The previous day's picture of the day, or null when that day has no manifest."
        ),
    )


class WikimediaPictureOfTheDayBackend(Protocol):
    """Protocol for a Wikimedia POTD backend that this provider depends on."""

    async def upload_picture_of_the_day(self) -> bool:  # pragma: no cover
        """Orchestrates fetching the Featured API, extracting the Picture of the Day (POTD),
        downloading and uploading images, and generating and uploading the POTD JSON manifest.

        Returns:
            Bool. True if success, False if failure.
        """
        ...

    async def bulk_upload_curated_pictures(self) -> list[str]:  # pragma: no cover
        """Upload the picture for every curated date from today (UTC) onwards.

        Returns:
            The dates (YYYY-MM-DD) that failed to upload. Empty when every day succeeded.
        """
        ...

    async def download_and_upload_potd_images(
        self, potd: PictureOfTheDay, day: date | None = None
    ) -> tuple[HttpUrl, HttpUrl]:  # pragma: no cover
        """Download and upload potd thumbnail and high resolution images.

        The high resolution image is downscaled to fit `image_max_dimension` and re-encoded
        as WebP before upload; the thumbnail is uploaded unmodified.

        Returns:
            tuple[HttpUrl, HttpUrl]. Raises WikimediaPotdError on failure.
        """
        ...

    async def fetch_picture_of_the_day(
        self, lang: str, day: date | None = None
    ) -> dict:  # pragma: no cover
        """Fetch the Wikimedia Featured API picture for `day` (defaults to today) in `lang`.

        Returns:
            The parsed JSON response as a dict. Raises WikimediaPotdError on failure.
        """
        ...

    async def discover_languages(self, date_str: str) -> set[str]:  # pragma: no cover
        """Discover the languages that have an authored POTD description for `date_str`.

        Returns:
            A set of language codes with an authored description, excluding the default
            language (en).
        """
        ...

    async def download_potd_image(self, url: HttpUrl) -> Image:  # pragma: no cover
        """Download the image using the image URL.

        Returns:
            An Image object containing the binary content and content type.
            Raises WikimediaPotdError on failure.
        """
        ...

    def upload_potd_image(
        self, image: Image, is_thumbnail: bool, day: date | None = None
    ) -> str:  # pragma: no cover
        """Upload an image to the bucket under `day` (defaults to today).

        Returns:
            Public gcs bucket cdn url (str) of the uploaded image.
            Raises WikimediaPotdError on failure.
        """
        ...

    def upload_potd_manifest(
        self, potd: PictureOfTheDay, day: date | None = None
    ) -> None:  # pragma: no cover
        """Build and upload the manifest for `day` (defaults to today) to the gcs bucket.

        Raises WikimediaPotdError on failure.
        """
        ...

    def fetch_potd_from_gcs_bucket(
        self, day: date | None = None
    ) -> PictureOfTheDay | None:  # pragma: no cover
        """Fetch the PictureOfTheDay object for `day` (defaults to today) from the gcs bucket.

        Returns:
            A PictureOfTheDay object if available, otherwise None.
        """
        ...

    async def shutdown(self) -> None:  # pragma: no cover
        """Shutdown the backend.

        Returns:
            None.
        """
