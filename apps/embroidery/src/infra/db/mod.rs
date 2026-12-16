//! PostgreSQL: the connection pool, migrations, startup checks and the repositories.
//!
//! All SQL in the crate lives in this module. Queries use `sqlx::query!` and `query_as!`, which
//! sqlx checks against the schema at compile time, from a database or from the committed `.sqlx/`
//! metadata. Repositories return domain types; a missing row is `Ok(None)`, not an error.

mod entities;
mod images;
mod job_runs;
mod lookup;
mod rows;

use std::collections::BTreeSet;

use secrecy::ExposeSecret as _;
use sqlx::{PgPool, migrate::Migrator, postgres::PgPoolOptions};

pub use entities::EntityRepo;
pub use images::ImageRepo;
pub use job_runs::{JobRunId, JobRunRepo};
pub use lookup::LookupMismatch;
pub use rows::{CorruptReason, CorruptRow};

use crate::{
    config::DatabaseConfig,
    domain::{Kind, Role, Variant},
};

/// The migrations in `migrations/`, embedded in the binary.
pub static MIGRATOR: Migrator = sqlx::migrate!("./migrations");

/// Errors from the repositories.
#[derive(Debug, thiserror::Error)]
pub enum DbError {
    #[error(transparent)]
    Query(#[from] sqlx::Error),
    #[error(transparent)]
    CorruptRow(#[from] CorruptRow),
    /// `finish` on a run that is unknown or already finished: the caller lost track of its run.
    #[error("job run {0} isn't running")]
    JobRunNotRunning(JobRunId),
}

/// Why the database isn't ready for this binary.
#[derive(Debug, thiserror::Error)]
pub enum StartupError {
    #[error(
        "database schema is at version {}, this binary needs {expected} (missing {missing:?}); run `embroidery migrate`",
        applied.map_or_else(|| "none".to_owned(), |v| v.to_string())
    )]
    SchemaBehind {
        /// The highest applied version, `None` for an unmigrated database.
        applied: Option<i64>,
        expected: i64,
        missing: Vec<i64>,
    },
    #[error("lookup tables don't match the binary: {}", display_all(.0))]
    LookupTables(Vec<LookupMismatch>),
    #[error(transparent)]
    Query(#[from] sqlx::Error),
}

fn display_all(mismatches: &[LookupMismatch]) -> String {
    mismatches
        .iter()
        .map(ToString::to_string)
        .collect::<Vec<_>>()
        .join("; ")
}

/// Opens a pool. Each process has its own; it connects once here, so a wrong URL or an unreachable
/// server fails at startup instead of at the first request.
///
/// # Errors
///
/// Fails if the first connection fails.
pub async fn connect(config: &DatabaseConfig) -> Result<PgPool, sqlx::Error> {
    PgPoolOptions::new()
        .max_connections(config.max_connections)
        .acquire_timeout(config.acquire_timeout)
        .connect(config.url.expose_secret())
        .await
}

/// Applies pending migrations. sqlx holds an advisory lock while it migrates, so two concurrent
/// runs can't apply the same migration twice.
///
/// # Errors
///
/// Fails if a migration fails, or if the database has applied a migration that this binary
/// doesn't contain or whose checksum differs.
pub async fn migrate(pool: &PgPool) -> Result<(), sqlx::migrate::MigrateError> {
    MIGRATOR.run(pool).await
}

/// Checks that the database is ready for this binary: every embedded migration is applied, and the
/// lookup tables match the enums. Every subcommand except `migrate` runs this at startup.
///
/// # Errors
///
/// Fails with [`StartupError::SchemaBehind`] or [`StartupError::LookupTables`], or if a query
/// fails.
pub async fn check_startup(pool: &PgPool) -> Result<(), StartupError> {
    check_schema(pool).await?;
    check_lookup_tables(pool).await
}

/// Fails if a migration embedded in this binary isn't applied.
///
/// A database ahead of the binary passes: migrations must work with the previous release, and the
/// stable pods keep serving after a canary has migrated (`decisions/deploying-embroidery.md`,
/// "Migrations in the rollout").
///
/// # Errors
///
/// Fails with [`StartupError::SchemaBehind`], or if a query fails.
pub async fn check_schema(pool: &PgPool) -> Result<(), StartupError> {
    let migrated =
        sqlx::query_scalar!(r#"SELECT to_regclass('_sqlx_migrations') IS NOT NULL AS "exists!""#)
            .fetch_one(pool)
            .await?;
    let applied: Vec<i64> = if migrated {
        sqlx::query_scalar!("SELECT version FROM _sqlx_migrations WHERE success")
            .fetch_all(pool)
            .await?
    } else {
        Vec::new()
    };

    let expected = MIGRATOR.iter().map(|m| m.version);
    match missing_migrations(expected, &applied) {
        None => Ok(()),
        Some((expected, missing)) => Err(StartupError::SchemaBehind {
            applied: applied.iter().copied().max(),
            expected,
            missing,
        }),
    }
}

/// The highest expected version and the expected versions not in `applied`, if any are missing.
fn missing_migrations(
    expected: impl Iterator<Item = i64>,
    applied: &[i64],
) -> Option<(i64, Vec<i64>)> {
    let applied: BTreeSet<i64> = applied.iter().copied().collect();
    let expected: BTreeSet<i64> = expected.collect();
    let missing: Vec<i64> = expected.difference(&applied).copied().collect();
    let highest = expected.last().copied()?;
    (!missing.is_empty()).then_some((highest, missing))
}

/// Fails if `kinds`, `image_roles` or `image_variants` differs from [`Kind`], [`Role`] or
/// [`Variant`]. The error lists every difference in every table.
///
/// # Errors
///
/// Fails with [`StartupError::LookupTables`], or if a query fails.
pub async fn check_lookup_tables(pool: &PgPool) -> Result<(), StartupError> {
    let kinds = sqlx::query!("SELECT id, name FROM kinds")
        .fetch_all(pool)
        .await?
        .into_iter()
        .map(|row| (row.id, row.name))
        .collect();
    let roles = sqlx::query!("SELECT id, name FROM image_roles")
        .fetch_all(pool)
        .await?
        .into_iter()
        .map(|row| (row.id, row.name))
        .collect();
    let variants = sqlx::query!("SELECT id, name FROM image_variants")
        .fetch_all(pool)
        .await?
        .into_iter()
        .map(|row| (row.id, row.name))
        .collect();

    let mismatches: Vec<_> = [
        lookup::compare::<Kind>(kinds),
        lookup::compare::<Role>(roles),
        lookup::compare::<Variant>(variants),
    ]
    .into_iter()
    .flatten()
    .collect();

    if mismatches.is_empty() {
        Ok(())
    } else {
        Err(StartupError::LookupTables(mismatches))
    }
}

/// Runs `SELECT 1`, for the readiness check. The caller applies its own timeout.
///
/// # Errors
///
/// Fails if no connection can be acquired or the query fails.
pub async fn ping(pool: &PgPool) -> Result<(), sqlx::Error> {
    sqlx::query!("SELECT 1 AS one").fetch_one(pool).await?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn all_applied_is_ok() {
        assert_eq!(missing_migrations([1, 2].into_iter(), &[1, 2]), None);
    }

    #[test]
    fn database_ahead_is_ok() {
        assert_eq!(missing_migrations([1, 2].into_iter(), &[1, 2, 3]), None);
    }

    #[test]
    fn database_behind_lists_missing_versions() {
        assert_eq!(
            missing_migrations([1, 2, 3].into_iter(), &[1]),
            Some((3, vec![2, 3]))
        );
    }

    #[test]
    fn schema_behind_message_shows_both_versions() {
        let err = StartupError::SchemaBehind {
            applied: None,
            expected: 20_261_110_000_400,
            missing: vec![20_261_110_000_400],
        };

        assert_eq!(
            err.to_string(),
            "database schema is at version none, this binary needs 20261110000400 \
             (missing [20261110000400]); run `embroidery migrate`"
        );
    }

    #[test]
    fn embedded_migrations_are_present() {
        assert!(MIGRATOR.iter().count() >= 5);
    }
}
