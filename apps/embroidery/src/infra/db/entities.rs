//! Reads and writes of `entities`.

use sqlx::PgPool;

use super::{DbError, lookup::Lookup as _, rows::EntityRow};
use crate::domain::{Entity, Uri};

#[derive(Debug, Clone)]
pub struct EntityRepo {
    pool: PgPool,
}

impl EntityRepo {
    #[must_use]
    pub fn new(pool: PgPool) -> Self {
        Self { pool }
    }

    /// The entity stored for `uri`, if any.
    ///
    /// # Errors
    ///
    /// Fails if the query fails or the row can't be read.
    pub async fn find_by_uri(&self, uri: &Uri) -> Result<Option<Entity>, DbError> {
        let row = sqlx::query_as!(
            EntityRow,
            "SELECT id, kind_id, key, display_name, next_attempt_at, created_at, updated_at
             FROM entities
             WHERE kind_id = $1 AND key = $2",
            uri.kind().id(),
            uri.key(),
        )
        .fetch_optional(&self.pool)
        .await?;
        Ok(row.map(Entity::try_from).transpose()?)
    }

    /// Returns the entity for `uri`, inserting it if it doesn't exist. A new entity of a fetched
    /// kind is due at once; one of a curated kind is never scheduled. An existing row is returned
    /// unchanged, so repeated registrations don't touch `updated_at`.
    ///
    /// # Errors
    ///
    /// Fails if the query fails or the row can't be read.
    pub async fn register(&self, uri: &Uri) -> Result<Entity, DbError> {
        // `ON CONFLICT DO UPDATE` would return the existing row in one statement, but it counts as
        // an update and fires the `updated_at` trigger. `DO NOTHING` returns no row on conflict, and
        // a SELECT in the same statement can't see a row that a concurrent transaction committed
        // after the statement started; the SELECT therefore runs as its own statement.
        let row = sqlx::query_as!(
            EntityRow,
            "INSERT INTO entities (kind_id, key, next_attempt_at)
             VALUES ($1, $2, CASE WHEN $3 THEN now() END)
             ON CONFLICT (kind_id, key) DO NOTHING
             RETURNING id, kind_id, key, display_name, next_attempt_at, created_at, updated_at",
            uri.kind().id(),
            uri.key(),
            uri.kind().is_fetched(),
        )
        .fetch_optional(&self.pool)
        .await?;

        if let Some(row) = row {
            return Ok(Entity::try_from(row)?);
        }
        // The conflict proves the row exists, and only an operator deletes entities, so a missing
        // row here is an error worth surfacing rather than a reason to retry.
        self.find_by_uri(uri)
            .await?
            .ok_or(DbError::Query(sqlx::Error::RowNotFound))
    }
}
