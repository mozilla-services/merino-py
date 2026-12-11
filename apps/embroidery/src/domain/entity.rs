//! Entities: the things Embroidery stores images for, and when they're fetched next.

use time::OffsetDateTime;

use super::Uri;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub struct EntityId(pub i64);

/// A stored entity. Fetch history and demand are separate tables, and whether an entity is ready
/// follows from its current images.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Entity {
    pub id: EntityId,
    pub uri: Uri,
    pub display_name: Option<String>,
    /// `None` for entities the scraper never fetches on its own, such as curated kinds.
    pub next_attempt_at: Option<OffsetDateTime>,
    pub created_at: OffsetDateTime,
    pub updated_at: OffsetDateTime,
}
