"""Util module containing blocklists for Dynamic Wikipedia and Top Picks providers."""

import base64
import csv
from importlib.resources import files

# Base64 encoded title CSVs in `merino/data/wikipedia/`, shared by the Wikipedia jobs.
WIKIPEDIA_TITLE_BLOCKLIST_FILES: tuple[str, ...] = (
    "page_ignore.csv",
    "dynamic_wikipedia_blocklist.csv",
)

# Emergency blocklist for the Wikipedia provider. Stop gap before indexer reruns.
WIKIPEDIA_TITLE_BLOCKLIST: set[str] = {
    "YW5pbWFsIHNhY3JpZmljZQ==",
    "YW5pbWFsIHNleA==",
    "YW5pbWFsIHNleHVhbCBiZWhhdmlvdXI=",
    "YW5pbWFsIHNsYXVnaHRlcg==",
    "YW5pbWFsIHN1aWNpZGU=",
    "d2lraXBlZGlhIC0gYW5pbWFsIHNhY3JpZmljZQ==",
    "d2lraXBlZGlhIC0gYW5pbWFsIHNleA==",
    "d2lraXBlZGlhIC0gYW5pbWFsIHNleHVhbCBiZWhhdmlvdXI=",
    "d2lraXBlZGlhIC0gYW5pbWFsIHNsYXVnaHRlcg==",
    "d2lraXBlZGlhIC0gYW5pbWFsIHN1aWNpZGU=",
}
TOP_PICKS_BLOCKLIST: set[str] = {
    "4channel",
    "draftkings",
    "furaffinity",
    "internalfb",
    "megapersonals",
    "myvidster",
    "rt",
    "sniffies",
    "thegatewaypundit",
    "urbandictionary",
    "winloot",
    "worldstarhiphop",
}


def encode_wikipedia_title(title: str) -> str:
    """Lowercase and base64 encode a title, as stored in `WIKIPEDIA_TITLE_BLOCKLIST`."""
    return base64.b64encode(title.lower().encode("utf-8")).decode("ascii")


def decode_wikipedia_title(encoded: str) -> str:
    """Decode a base64 encoded blocklist title."""
    return base64.b64decode(encoded).decode("utf-8")


def normalize_wikipedia_title(title: str) -> str:
    """Snake case and casefold a title for blocklist matching."""
    return title.replace(" ", "_").casefold()


def load_wikipedia_title_blocklist() -> set[str]:
    """Load the shared Wikipedia title blocklists as normalized titles."""
    directory = files("merino.data") / "wikipedia"
    titles: set[str] = set()
    for name in WIKIPEDIA_TITLE_BLOCKLIST_FILES:
        with (directory / name).open(encoding="utf-8") as f:
            titles.update(
                normalize_wikipedia_title(decode_wikipedia_title(row["title"]))
                for row in csv.DictReader(f)
            )
    return titles
