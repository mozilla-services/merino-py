"""Utility functions for parsing Wikimedia Featured API picture of the day data."""

import re
from datetime import date, datetime, timezone
from pydantic import HttpUrl

from merino.providers.rss.wikimedia_potd.backends.curated_potd_dates import (
    CURATED_POTD_DATE_MAPPING,
)
from merino.providers.rss.wikimedia_potd.backends.protocol import (
    PictureOfTheDay,
    PictureOfTheDayBase,
    WikimediaPotdError,
)

# Commons stores each language's POTD description on its own template subpage titled
# "Template:Potd/{date} ({lang})", so the trailing parenthesized code is the language.
# The bare "Template:Potd/{date}" page (the file selector) has no suffix and is ignored.
POTD_DESCRIPTION_LANG_RE = re.compile(r"\(([\w-]+)\)$")

# Image file extensions we accept for POTD assets.
POTD_IMAGE_EXTENSIONS = frozenset({"jpg", "jpeg", "png", "webp"})


def parse_potd(data: dict, day: date | None = None) -> PictureOfTheDay:
    """Parse the Wikimedia Featured API response into a PictureOfTheDay.

    `day` is the date the picture is served for and defaults to today (UTC).

    Returns:
        A PictureOfTheDay instance. Raises WikimediaPotdError if required data is missing.
    """
    image = data.get("image")
    if not image:
        raise WikimediaPotdError("Wikimedia potd featured response missing 'image'")

    # The Featured API returns both the thumbnail and full-res source urls directly.
    thumbnail_url = image.get("thumbnail", {}).get("source")
    high_res_url = image.get("image", {}).get("source")
    if not thumbnail_url or not high_res_url:
        raise WikimediaPotdError("Wikimedia potd missing image source url(s)")

    day = day or datetime.now(timezone.utc).date()
    description = image.get("description", {})
    # this field gets mapped to "author"
    artist = image.get("artist", {}).get("text", "")
    lic = image.get("license", {})
    file_page = image.get("file_page")

    return PictureOfTheDay(
        title=f"Wikimedia Commons Picture of the Day for {day:%B} {day.day}",
        published_date=day.isoformat(),
        thumbnail_image_url=HttpUrl(thumbnail_url),
        high_res_image_url=HttpUrl(high_res_url),
        description=description.get("text", ""),
        # truncate author name if more than 50 chars
        author=artist[0:50] + "..." if len(artist) > 50 else artist,
        file_page=HttpUrl(file_page) if file_page else None,
        license_label=lic.get("type", ""),
        license_link=HttpUrl(lic["url"]) if lic.get("url") else None,
    )


def extract_image_description_with_lang_code(data: dict) -> tuple[str, str]:
    """Extract the image description language and text from a Wikimedia Featured API response.

    Returns:
        A (lang, text) tuple. Both are empty strings when the description is absent.
    """
    description = data.get("image", {}).get("description", {})
    return description.get("lang", ""), description.get("text", "")


def parse_discovered_languages(commons_data: dict) -> set[str]:
    """Extract POTD description language codes from a Commons allpages response.

    Returns:
        A set of discovered language codes, in the order returned by the API.
    """
    pages = commons_data.get("query", {}).get("allpages", [])

    discovered_languages: set[str] = set()

    for page in pages:
        match = POTD_DESCRIPTION_LANG_RE.search(page.get("title", ""))
        if match:
            discovered_languages.add(match.group(1))

    return discovered_languages


def build_potd_bucket_directory_path(day: date | None = None) -> str:
    """Build the dated gcs bucket directory path where a day's potd assets are stored.

    `day` defaults to today (UTC).
    """
    day = day or datetime.now(timezone.utc).date()
    # YYYY-MM-DD format
    return f"wikimedia_potd/{day.isoformat()}/"


def resolve_potd_content_date(fx_date: str) -> str:
    """Return the Wikimedia POTD date to query for the Firefox date `fx_date`.

    Firefox dates with an approved picture return that picture's Wikimedia Commons date.
    Every other date returns `fx_date` unchanged, so those days keep serving the live
    picture of the day.

    Returns:
        A YYYY-MM-DD date string.
    """
    return CURATED_POTD_DATE_MAPPING.get(fx_date, fx_date)


def as_previous_entry(potd: PictureOfTheDay | None) -> PictureOfTheDayBase | None:
    """Prepare the previous day's manifest for embedding under today's `previous`.

    The entry type has no `previous` field, so that day's own chain back through earlier
    days drops away and each published manifest stays exactly one day deep.

    Returns:
        The entry to embed, or None when that day published no manifest.
    """
    if potd is None:
        return None

    return PictureOfTheDayBase.model_validate(potd.model_dump())


def is_valid_potd_image_url(url: HttpUrl) -> bool:
    """Validate url is an image url. Only the url path is inspected, so thumbnail urls carrying a query string or fragment
    (e.g. the utm_* tracking params Wikimedia appends) are still recognized as images.
    """
    path = url.path or ""
    return path.rsplit(".", 1)[-1].lower() in POTD_IMAGE_EXTENSIONS
