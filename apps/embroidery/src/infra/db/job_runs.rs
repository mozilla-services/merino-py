//! Writes of `job_runs`: one row per run of a batch job, with its counters.

use std::fmt;

use serde::Serialize;
use sqlx::{PgPool, types::Json};

use super::DbError;
use crate::domain::{Job, RunOutcome};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub struct JobRunId(i64);

impl fmt::Display for JobRunId {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        self.0.fmt(f)
    }
}

#[derive(Debug, Clone)]
pub struct JobRunRepo {
    pool: PgPool,
}

impl JobRunRepo {
    #[must_use]
    pub fn new(pool: PgPool) -> Self {
        Self { pool }
    }

    /// Records the start of a run of `job`, as `running`.
    ///
    /// # Errors
    ///
    /// Fails if the query fails.
    pub async fn start(&self, job: Job) -> Result<JobRunId, DbError> {
        let id = sqlx::query_scalar!(
            "INSERT INTO job_runs (job) VALUES ($1) RETURNING id",
            job.as_str(),
        )
        .fetch_one(&self.pool)
        .await?;
        Ok(JobRunId(id))
    }

    /// Records the end of a running run with its outcome and counters. Each job passes its own
    /// stats struct, which is stored as JSON.
    ///
    /// # Errors
    ///
    /// Fails with [`DbError::JobRunNotRunning`] if the run is unknown or already finished, or if
    /// the query fails.
    pub async fn finish<S: Serialize + Sync>(
        &self,
        id: JobRunId,
        outcome: RunOutcome,
        stats: &S,
    ) -> Result<(), DbError> {
        let result = sqlx::query!(
            "UPDATE job_runs
             SET finished_at = now(), status = $2, stats = $3
             WHERE id = $1 AND status = 'running'",
            id.0,
            outcome.as_str(),
            Json(stats) as _,
        )
        .execute(&self.pool)
        .await?;
        if result.rows_affected() == 0 {
            return Err(DbError::JobRunNotRunning(id));
        }
        Ok(())
    }
}
