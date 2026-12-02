//! State shared by every handler.

use sqlx::PgPool;

/// Cheap to clone: handlers receive a copy per request, and `PgPool` is a handle to a shared pool.
#[derive(Clone)]
pub struct AppState {
    db: PgPool,
}

impl AppState {
    #[must_use]
    pub fn new(db: PgPool) -> Self {
        Self { db }
    }

    pub(crate) fn db(&self) -> &PgPool {
        &self.db
    }
}
