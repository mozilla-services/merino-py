//! Entities: the things Embroidery stores images for, and their fetch state.

use time::OffsetDateTime;

use super::Uri;

named_enum! {
    /// Where an entity stands in the fetch cycle.
    pub enum FetchStatus ("fetch status") {
        /// Registered, no image yet.
        Pending => "pending",
        /// Has a current image.
        Ready => "ready",
        /// Fetching failed often enough that lookups stop waiting for it.
        Unavailable => "unavailable",
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub struct EntityId(pub i64);

/// A stored entity. Demand (`requested_by`) and `attrs` join this type with the tickets that read
/// them.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Entity {
    pub id: EntityId,
    pub uri: Uri,
    pub display_name: Option<String>,
    pub status: FetchStatus,
    /// `None` for entities the scraper never fetches on its own, such as curated kinds.
    pub next_attempt_at: Option<OffsetDateTime>,
    pub failure_count: u32,
    pub last_error: Option<String>,
    pub created_at: OffsetDateTime,
    pub updated_at: OffsetDateTime,
}
