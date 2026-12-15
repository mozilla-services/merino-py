//! The fixed ids of the lookup tables `kinds`, `image_roles` and `image_variants`.
//!
//! The ids live here, not in `domain`, because they're a storage detail: the domain knows a kind by
//! its variant, the database by its id. The seed rows in
//! `migrations/20261110000000_lookup_tables.sql` use the same ids, and [`super::check_startup`]
//! fails if the two disagree.

use std::fmt;

use crate::domain::{Kind, Role, Variant};

/// An enum mirrored by a lookup table.
pub(super) trait Lookup: Copy + Eq + 'static {
    const TABLE: &'static str;

    fn all() -> &'static [Self];
    fn id(self) -> i16;
    fn name(self) -> &'static str;
}

impl Lookup for Kind {
    const TABLE: &'static str = "kinds";

    fn all() -> &'static [Self] {
        &Self::ALL
    }

    fn id(self) -> i16 {
        match self {
            Self::Domain => 1,
            Self::Airline => 2,
            Self::Sports => 3,
        }
    }

    fn name(self) -> &'static str {
        self.as_str()
    }
}

impl Lookup for Role {
    const TABLE: &'static str = "image_roles";

    fn all() -> &'static [Self] {
        Self::ALL
    }

    fn id(self) -> i16 {
        match self {
            Self::Icon => 1,
            Self::Logo => 2,
        }
    }

    fn name(self) -> &'static str {
        self.as_str()
    }
}

impl Lookup for Variant {
    const TABLE: &'static str = "image_variants";

    fn all() -> &'static [Self] {
        Self::ALL
    }

    fn id(self) -> i16 {
        match self {
            Self::Default => 1,
            Self::Light => 2,
            Self::Dark => 3,
        }
    }

    fn name(self) -> &'static str {
        self.as_str()
    }
}

/// The variant stored as `id`, or `None` for an id this binary doesn't know.
pub(super) fn from_id<T: Lookup>(id: i16) -> Option<T> {
    T::all().iter().copied().find(|value| value.id() == id)
}

/// How a lookup table differs from its enum. A renamed row shows up in both lists.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LookupMismatch {
    pub table: &'static str,
    /// Variants without a row of the same id and name.
    pub missing: Vec<(i16, &'static str)>,
    /// Rows without a variant of the same id and name.
    pub unexpected: Vec<(i16, String)>,
}

impl fmt::Display for LookupMismatch {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let pairs = |pairs: Vec<String>| {
            if pairs.is_empty() {
                "none".to_owned()
            } else {
                pairs.join(", ")
            }
        };
        write!(
            f,
            "{}: missing rows {}; rows without a variant {}",
            self.table,
            pairs(
                self.missing
                    .iter()
                    .map(|(id, name)| format!("({id}, {name})"))
                    .collect()
            ),
            pairs(
                self.unexpected
                    .iter()
                    .map(|(id, name)| format!("({id}, {name})"))
                    .collect()
            ),
        )
    }
}

/// Compares the `(id, name)` rows of `T`'s table with `T`'s variants.
pub(super) fn compare<T: Lookup>(rows: Vec<(i16, String)>) -> Option<LookupMismatch> {
    let missing: Vec<_> = T::all()
        .iter()
        .map(|value| (value.id(), value.name()))
        .filter(|(id, name)| {
            !rows
                .iter()
                .any(|(row_id, row_name)| row_id == id && row_name == name)
        })
        .collect();
    let unexpected: Vec<_> = rows
        .into_iter()
        .filter(|(id, name)| from_id::<T>(*id).is_none_or(|value| value.name() != name))
        .collect();

    if missing.is_empty() && unexpected.is_empty() {
        None
    } else {
        Some(LookupMismatch {
            table: T::TABLE,
            missing,
            unexpected,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn rows(pairs: &[(i16, &str)]) -> Vec<(i16, String)> {
        pairs
            .iter()
            .map(|(id, name)| (*id, (*name).to_owned()))
            .collect()
    }

    #[test]
    fn ids_are_unique_per_table() {
        fn assert_unique<T: Lookup>() {
            let mut ids: Vec<_> = T::all().iter().map(|value| value.id()).collect();
            ids.sort_unstable();
            ids.dedup();
            assert_eq!(ids.len(), T::all().len(), "duplicate id in {}", T::TABLE);
        }
        assert_unique::<Kind>();
        assert_unique::<Role>();
        assert_unique::<Variant>();
    }

    #[test]
    fn from_id_inverts_id() {
        for kind in Kind::ALL {
            assert_eq!(from_id::<Kind>(kind.id()), Some(kind));
        }
        assert_eq!(from_id::<Kind>(99), None);
    }

    #[test]
    fn matching_rows_have_no_mismatch() {
        let seeded = rows(&[(1, "domain"), (2, "airline"), (3, "sports")]);

        assert_eq!(compare::<Kind>(seeded), None);
    }

    #[test]
    fn variant_without_row_is_missing() {
        let mismatch = compare::<Kind>(rows(&[(1, "domain"), (2, "airline")])).unwrap();

        assert_eq!(mismatch.missing, vec![(3, "sports")]);
        assert_eq!(mismatch.unexpected, Vec::<(i16, String)>::new());
    }

    #[test]
    fn row_without_variant_is_unexpected() {
        let mismatch = compare::<Role>(rows(&[(1, "icon"), (2, "logo"), (3, "banner")])).unwrap();

        assert_eq!(mismatch.missing, Vec::<(i16, &str)>::new());
        assert_eq!(mismatch.unexpected, rows(&[(3, "banner")]));
    }

    #[test]
    fn renamed_row_is_missing_and_unexpected() {
        let mismatch =
            compare::<Variant>(rows(&[(1, "default"), (2, "light"), (3, "night")])).unwrap();

        assert_eq!(
            mismatch.to_string(),
            "image_variants: missing rows (3, dark); rows without a variant (3, night)"
        );
    }
}
