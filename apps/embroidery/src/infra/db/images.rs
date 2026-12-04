//! Reads and writes of `images`.

use sqlx::PgPool;

use super::{DbError, rows::ImageRow};
use crate::domain::{EntityId, Image};

#[derive(Debug, Clone)]
pub struct ImageRepo {
    pool: PgPool,
}

impl ImageRepo {
    #[must_use]
    pub fn new(pool: PgPool) -> Self {
        Self { pool }
    }

    /// The entity's current images, at most one per role, variant and format, ordered by those.
    ///
    /// # Errors
    ///
    /// Fails if the query fails or a row can't be read.
    pub async fn current_for_entity(&self, entity_id: EntityId) -> Result<Vec<Image>, DbError> {
        let rows = sqlx::query_as!(
            ImageRow,
            "SELECT id, entity_id, role_id, variant_id, format, width, height, blob_key,
                    content_sha256, origin, source_url, created_at, superseded_at
             FROM images
             WHERE entity_id = $1 AND superseded_at IS NULL
             ORDER BY role_id, variant_id, format",
            entity_id.0,
        )
        .fetch_all(&self.pool)
        .await?;
        rows.into_iter()
            .map(|row| Image::try_from(row).map_err(DbError::from))
            .collect()
    }
}
