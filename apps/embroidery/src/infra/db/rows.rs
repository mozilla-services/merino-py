//! Database rows and their conversion into domain types.
//!
//! Conversions are `TryFrom`: a row that a newer binary wrote, or a manual fix, can hold a value
//! this binary doesn't know. Failing loudly beats misreading it.

use std::str::FromStr;

use time::OffsetDateTime;

use super::lookup::{self, Lookup};
use crate::domain::{
    Entity, EntityId, FetchStatus, Format, Image, ImageId, Kind, Origin, Role, UnknownName, Uri,
    UriError, Variant,
};

#[derive(Debug)]
pub(super) struct EntityRow {
    pub(super) id: i64,
    pub(super) kind_id: i16,
    pub(super) key: String,
    pub(super) display_name: Option<String>,
    pub(super) status: String,
    pub(super) next_attempt_at: Option<OffsetDateTime>,
    pub(super) failure_count: i32,
    pub(super) last_error: Option<String>,
    pub(super) created_at: OffsetDateTime,
    pub(super) updated_at: OffsetDateTime,
}

#[derive(Debug)]
pub(super) struct ImageRow {
    pub(super) id: i64,
    pub(super) entity_id: i64,
    pub(super) role_id: i16,
    pub(super) variant_id: i16,
    pub(super) format: String,
    pub(super) width: Option<i32>,
    pub(super) height: Option<i32>,
    pub(super) blob_key: String,
    pub(super) content_sha256: String,
    pub(super) origin: String,
    pub(super) source_url: Option<String>,
    pub(super) created_at: OffsetDateTime,
    pub(super) superseded_at: Option<OffsetDateTime>,
}

/// A row with a value this binary can't represent.
#[derive(Debug, thiserror::Error)]
#[error("{table} row {id} can't be read: {reason}")]
pub struct CorruptRow {
    pub table: &'static str,
    pub id: i64,
    pub reason: CorruptReason,
}

#[derive(Debug, thiserror::Error)]
pub enum CorruptReason {
    #[error("{column} = {id} isn't a known id")]
    UnknownId { column: &'static str, id: i16 },
    #[error("{column}: {source}")]
    UnknownName {
        column: &'static str,
        source: UnknownName,
    },
    #[error("key: {0}")]
    InvalidKey(UriError),
    #[error("{column} = {value} is out of range")]
    OutOfRange { column: &'static str, value: i32 },
}

fn lookup<T: Lookup>(column: &'static str, id: i16) -> Result<T, CorruptReason> {
    lookup::from_id(id).ok_or(CorruptReason::UnknownId { column, id })
}

fn name<T: FromStr<Err = UnknownName>>(column: &'static str, s: &str) -> Result<T, CorruptReason> {
    s.parse()
        .map_err(|source| CorruptReason::UnknownName { column, source })
}

fn unsigned(column: &'static str, value: i32) -> Result<u32, CorruptReason> {
    u32::try_from(value).map_err(|_| CorruptReason::OutOfRange { column, value })
}

impl TryFrom<EntityRow> for Entity {
    type Error = CorruptRow;

    fn try_from(row: EntityRow) -> Result<Self, Self::Error> {
        let id = row.id;
        let convert = move || -> Result<Self, CorruptReason> {
            let kind: Kind = lookup("kind_id", row.kind_id)?;
            Ok(Self {
                id: EntityId(row.id),
                uri: Uri::new(kind, &row.key).map_err(CorruptReason::InvalidKey)?,
                display_name: row.display_name,
                status: name::<FetchStatus>("status", &row.status)?,
                next_attempt_at: row.next_attempt_at,
                failure_count: unsigned("failure_count", row.failure_count)?,
                last_error: row.last_error,
                created_at: row.created_at,
                updated_at: row.updated_at,
            })
        };
        convert().map_err(|reason| CorruptRow {
            table: "entities",
            id,
            reason,
        })
    }
}

impl TryFrom<ImageRow> for Image {
    type Error = CorruptRow;

    fn try_from(row: ImageRow) -> Result<Self, Self::Error> {
        let id = row.id;
        let convert = move || -> Result<Self, CorruptReason> {
            Ok(Self {
                id: ImageId(row.id),
                entity_id: EntityId(row.entity_id),
                role: lookup::<Role>("role_id", row.role_id)?,
                variant: lookup::<Variant>("variant_id", row.variant_id)?,
                format: name::<Format>("format", &row.format)?,
                width: row.width.map(|w| unsigned("width", w)).transpose()?,
                height: row.height.map(|h| unsigned("height", h)).transpose()?,
                blob_key: row.blob_key,
                content_sha256: row.content_sha256,
                origin: name::<Origin>("origin", &row.origin)?,
                source_url: row.source_url,
                created_at: row.created_at,
                superseded_at: row.superseded_at,
            })
        };
        convert().map_err(|reason| CorruptRow {
            table: "images",
            id,
            reason,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn entity_row() -> EntityRow {
        EntityRow {
            id: 7,
            kind_id: Kind::Domain.id(),
            key: "apple.com".to_owned(),
            display_name: None,
            status: "pending".to_owned(),
            next_attempt_at: None,
            failure_count: 0,
            last_error: None,
            created_at: OffsetDateTime::UNIX_EPOCH,
            updated_at: OffsetDateTime::UNIX_EPOCH,
        }
    }

    #[test]
    fn valid_row_converts() {
        let entity = Entity::try_from(entity_row()).unwrap();

        assert_eq!(entity.uri.to_string(), "domain:apple.com");
        assert_eq!(entity.status, FetchStatus::Pending);
    }

    #[test]
    fn unknown_kind_id_fails() {
        let row = EntityRow {
            kind_id: 99,
            ..entity_row()
        };

        let err = Entity::try_from(row).unwrap_err();

        assert!(matches!(
            err.reason,
            CorruptReason::UnknownId {
                column: "kind_id",
                id: 99
            }
        ));
        assert_eq!(
            err.to_string(),
            "entities row 7 can't be read: kind_id = 99 isn't a known id"
        );
    }

    #[test]
    fn unknown_status_fails() {
        let row = EntityRow {
            status: "archived".to_owned(),
            ..entity_row()
        };

        let err = Entity::try_from(row).unwrap_err();

        assert!(matches!(
            err.reason,
            CorruptReason::UnknownName {
                column: "status",
                ..
            }
        ));
    }

    #[test]
    fn key_that_fails_normalization_fails() {
        let row = EntityRow {
            key: "not a host".to_owned(),
            ..entity_row()
        };

        let err = Entity::try_from(row).unwrap_err();

        assert!(matches!(err.reason, CorruptReason::InvalidKey(_)));
    }

    #[test]
    fn negative_failure_count_fails() {
        let row = EntityRow {
            failure_count: -1,
            ..entity_row()
        };

        let err = Entity::try_from(row).unwrap_err();

        assert!(matches!(err.reason, CorruptReason::OutOfRange { .. }));
    }
}
