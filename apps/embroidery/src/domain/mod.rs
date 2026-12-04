//! Domain types: entity URIs, kinds, roles, variants, formats and fetch outcomes.
//!
//! Depends on the standard library, `serde`, `thiserror`, `time`, and `idna` and `psl` for host
//! names. No axum, sqlx, reqwest or `google_cloud_*`, so that every other layer can use these types
//! and tests need no I/O.

/// Defines a closed set of names with `ALL`, `as_str`, `Display` and `FromStr`.
///
/// A macro because the enums in this module differ only in their variants, and hand-written copies
/// of the same four impls drift apart. `FromStr` is exact and case-sensitive: these names come from
/// code and the database, not from people. `Kind` is written out by hand instead, because its
/// `FromStr` is case-insensitive and fails with a `UriError`.
macro_rules! named_enum {
    (
        $(#[$meta:meta])*
        $vis:vis enum $name:ident ($category:literal) {
            $( $(#[$variant_meta:meta])* $variant:ident => $str:literal ),+ $(,)?
        }
    ) => {
        $(#[$meta])*
        #[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
        $vis enum $name {
            $( $(#[$variant_meta])* $variant ),+
        }

        impl $name {
            pub const ALL: &[Self] = &[$(Self::$variant),+];

            #[must_use]
            pub fn as_str(self) -> &'static str {
                match self {
                    $(Self::$variant => $str),+
                }
            }
        }

        impl ::std::fmt::Display for $name {
            fn fmt(&self, f: &mut ::std::fmt::Formatter<'_>) -> ::std::fmt::Result {
                f.write_str(self.as_str())
            }
        }

        impl ::std::str::FromStr for $name {
            type Err = $crate::domain::UnknownName;

            fn from_str(s: &str) -> Result<Self, Self::Err> {
                Self::ALL
                    .iter()
                    .copied()
                    .find(|value| value.as_str() == s)
                    .ok_or($crate::domain::UnknownName {
                        category: $category,
                        expected: &[$($str),+],
                    })
            }
        }
    };
}

mod entity;
mod image;
mod job;
mod uri;

pub use entity::{Entity, EntityId, FetchStatus};
pub use image::{Format, Image, ImageId, Origin, Role, Variant};
pub use job::{Job, RunOutcome};
pub use uri::{Kind, Uri, UriError};

/// A string that isn't one of the names of an enum such as [`Role`] or [`Format`].
///
/// Omits the input, like [`UriError`], so it can be logged without leaking stored or fetched data.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
#[error("unknown {category}, expected one of: {}", expected.join(", "))]
pub struct UnknownName {
    pub category: &'static str,
    pub expected: &'static [&'static str],
}
