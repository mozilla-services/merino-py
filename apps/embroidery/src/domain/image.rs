//! Stored images: which picture of an entity (role, variant, format) and where it came from.

use time::OffsetDateTime;

use super::EntityId;

named_enum! {
    /// What the image shows.
    pub enum Role ("image role") {
        /// A site's favicon.
        Icon => "icon",
        /// A company or team mark.
        Logo => "logo",
    }
}

named_enum! {
    /// Which background the image is for.
    pub enum Variant ("image variant") {
        Default => "default",
        Light => "light",
        Dark => "dark",
    }
}

named_enum! {
    /// The decoded file format.
    pub enum Format ("image format") {
        Png => "png",
        Svg => "svg",
        Ico => "ico",
        Webp => "webp",
        Jpeg => "jpeg",
    }
}

named_enum! {
    /// How the image got into the store.
    pub enum Origin ("image origin") {
        /// Found by the scraper.
        Crawl => "crawl",
        /// Fetched from an override URL in the catalog.
        Override => "override",
        /// Copied from the Airflow job's manifest and logo files.
        Import => "import",
        /// Uploaded by a person.
        Upload => "upload",
    }
}

impl Format {
    /// The `Content-Type` for the blob upload and for responses.
    #[must_use]
    pub fn content_type(self) -> &'static str {
        match self {
            Self::Png => "image/png",
            Self::Svg => "image/svg+xml",
            // Not `image/vnd.microsoft.icon`: browsers and the Airflow job use `image/x-icon`.
            Self::Ico => "image/x-icon",
            Self::Webp => "image/webp",
            Self::Jpeg => "image/jpeg",
        }
    }

    /// The file extension in blob keys, without the dot.
    ///
    /// Equal to [`Format::as_str`] today, including `jpeg`, which matches the blob names the
    /// Airflow job wrote. Kept separate because the blob key and the stored format are two
    /// contracts: renaming one must not silently rename the other.
    #[must_use]
    pub fn extension(self) -> &'static str {
        match self {
            Self::Png => "png",
            Self::Svg => "svg",
            Self::Ico => "ico",
            Self::Webp => "webp",
            Self::Jpeg => "jpeg",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub struct ImageId(pub i64);

/// One stored image. `superseded_at` is `None` while it's current.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Image {
    pub id: ImageId,
    pub entity_id: EntityId,
    pub role: Role,
    pub variant: Variant,
    pub format: Format,
    pub width: Option<u32>,
    pub height: Option<u32>,
    pub blob_key: String,
    /// Lowercase hex.
    pub content_sha256: String,
    pub origin: Origin,
    pub source_url: Option<String>,
    pub created_at: OffsetDateTime,
    pub superseded_at: Option<OffsetDateTime>,
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn names_round_trip() {
        for role in Role::ALL {
            assert_eq!(role.as_str().parse::<Role>(), Ok(*role));
        }
        for variant in Variant::ALL {
            assert_eq!(variant.as_str().parse::<Variant>(), Ok(*variant));
        }
        for format in Format::ALL {
            assert_eq!(format.as_str().parse::<Format>(), Ok(*format));
        }
        for origin in Origin::ALL {
            assert_eq!(origin.as_str().parse::<Origin>(), Ok(*origin));
        }
    }

    #[test]
    fn unknown_name_lists_expected_names() {
        let err = "gif".parse::<Format>().unwrap_err();

        assert_eq!(
            err.to_string(),
            "unknown image format, expected one of: png, svg, ico, webp, jpeg"
        );
    }

    #[test]
    fn parsing_is_case_sensitive() {
        assert!("PNG".parse::<Format>().is_err());
    }
}
