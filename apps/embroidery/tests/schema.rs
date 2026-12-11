//! The migrations, their constraints, the startup checks and the repositories, against a real
//! PostgreSQL per test.

#![allow(
    clippy::unwrap_used,
    reason = "test helpers panic on unexpected failures"
)]

mod common;

use common::TestDb;
use embroidery::{
    domain::{EntityId, Format, Job, Kind, Origin, Role, RunOutcome, Uri, Variant},
    infra::db::{self, DbError, EntityRepo, ImageRepo, JobRunRepo, MIGRATOR, StartupError},
};
use serde::Serialize;
use sqlx::PgPool;

const FOREIGN_KEY_VIOLATION: &str = "23503";
const UNIQUE_VIOLATION: &str = "23505";
const CHECK_VIOLATION: &str = "23514";

const SHA256: &str = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855";

fn sqlstate(err: &sqlx::Error) -> String {
    match err
        .as_database_error()
        .and_then(sqlx::error::DatabaseError::code)
    {
        Some(code) => code.into_owned(),
        None => panic!("expected a database error, got {err}"),
    }
}

async fn insert_entity(pool: &PgPool, kind_id: i16, key: &str) -> Result<i64, sqlx::Error> {
    sqlx::query_scalar("INSERT INTO entities (kind_id, key) VALUES ($1, $2) RETURNING id")
        .bind(kind_id)
        .bind(key)
        .fetch_one(pool)
        .await
}

/// Inserts a `png` icon in the default variant unless the arguments say otherwise.
async fn insert_image(
    pool: &PgPool,
    entity_id: i64,
    role_id: i16,
    variant_id: i16,
    superseded: bool,
) -> Result<i64, sqlx::Error> {
    sqlx::query_scalar(
        "INSERT INTO images (entity_id, role_id, variant_id, format, blob_key, content_sha256,
                             origin, superseded_at)
         VALUES ($1, $2, $3, 'png', 'favicons/x.png', $4, 'crawl',
                 CASE WHEN $5 THEN now() END)
         RETURNING id",
    )
    .bind(entity_id)
    .bind(role_id)
    .bind(variant_id)
    .bind(SHA256)
    .bind(superseded)
    .fetch_one(pool)
    .await
}

async fn insert_job_run(pool: &PgPool) -> i64 {
    sqlx::query_scalar("INSERT INTO job_runs (job) VALUES ('scraper') RETURNING id")
        .fetch_one(pool)
        .await
        .unwrap()
}

async fn insert_attempt(
    pool: &PgPool,
    entity_id: i64,
    run_id: i64,
    outcome: &str,
    error_class: Option<&str>,
    error: Option<&str>,
) -> Result<(), sqlx::Error> {
    sqlx::query(
        "INSERT INTO fetch_attempts (entity_id, run_id, outcome, error_class, error)
         VALUES ($1, $2, $3, $4, $5)",
    )
    .bind(entity_id)
    .bind(run_id)
    .bind(outcome)
    .bind(error_class)
    .bind(error)
    .execute(pool)
    .await
    .map(drop)
}

async fn insert_demand(pool: &PgPool, entity_id: i64, caller: &str) -> Result<(), sqlx::Error> {
    sqlx::query("INSERT INTO entity_demand (entity_id, requested_by) VALUES ($1, $2)")
        .bind(entity_id)
        .bind(caller)
        .execute(pool)
        .await
        .map(drop)
}

async fn count(pool: &PgPool, sql: &'static str) -> i64 {
    sqlx::query_scalar(sql).fetch_one(pool).await.unwrap()
}

// Migrations

#[tokio::test]
async fn migrate_creates_seed_rows_and_a_second_run_applies_nothing() {
    let db = TestDb::migrated().await;
    let pool = db.pool();
    let applied = count(pool, "SELECT count(*) FROM _sqlx_migrations").await;

    db::migrate(pool).await.unwrap();

    assert_eq!(
        count(pool, "SELECT count(*) FROM _sqlx_migrations").await,
        applied
    );
    assert_eq!(count(pool, "SELECT count(*) FROM kinds").await, 3);
    assert_eq!(count(pool, "SELECT count(*) FROM image_roles").await, 2);
    assert_eq!(count(pool, "SELECT count(*) FROM image_variants").await, 3);
    for table in [
        "entities",
        "images",
        "blocklist",
        "job_runs",
        "fetch_attempts",
        "entity_demand",
    ] {
        let exists: bool = sqlx::query_scalar("SELECT to_regclass($1) IS NOT NULL")
            .bind(table)
            .fetch_one(pool)
            .await
            .unwrap();
        assert!(exists, "{table} is missing");
    }
}

// Constraints

#[tokio::test]
async fn unknown_kind_is_rejected() {
    let db = TestDb::migrated().await;

    let err = insert_entity(db.pool(), 99, "apple.com").await.unwrap_err();

    assert_eq!(sqlstate(&err), FOREIGN_KEY_VIOLATION);
}

#[tokio::test]
async fn unknown_kind_in_blocklist_is_rejected() {
    let db = TestDb::migrated().await;

    let err = sqlx::query(
        "INSERT INTO blocklist (kind_id, pattern, match_mode, reason, added_by)
         VALUES (99, 'example', 'label', 'test', 'test')",
    )
    .execute(db.pool())
    .await
    .unwrap_err();

    assert_eq!(sqlstate(&err), FOREIGN_KEY_VIOLATION);
}

#[tokio::test]
async fn unknown_role_or_variant_is_rejected() {
    let db = TestDb::migrated().await;
    let entity = insert_entity(db.pool(), 1, "apple.com").await.unwrap();

    let role = insert_image(db.pool(), entity, 99, 1, false)
        .await
        .unwrap_err();
    let variant = insert_image(db.pool(), entity, 1, 99, false)
        .await
        .unwrap_err();

    assert_eq!(sqlstate(&role), FOREIGN_KEY_VIOLATION);
    assert_eq!(sqlstate(&variant), FOREIGN_KEY_VIOLATION);
}

#[tokio::test]
async fn empty_key_is_rejected() {
    let db = TestDb::migrated().await;

    let err = insert_entity(db.pool(), 1, "").await.unwrap_err();

    assert_eq!(sqlstate(&err), CHECK_VIOLATION);
}

#[tokio::test]
async fn duplicate_entity_is_rejected() {
    let db = TestDb::migrated().await;
    insert_entity(db.pool(), 1, "apple.com").await.unwrap();

    let err = insert_entity(db.pool(), 1, "apple.com").await.unwrap_err();

    assert_eq!(sqlstate(&err), UNIQUE_VIOLATION);
}

#[tokio::test]
async fn malformed_sha256_is_rejected() {
    let db = TestDb::migrated().await;
    let entity = insert_entity(db.pool(), 1, "apple.com").await.unwrap();

    let err = sqlx::query(
        "INSERT INTO images (entity_id, role_id, variant_id, format, blob_key, content_sha256,
                             origin)
         VALUES ($1, 1, 1, 'png', 'favicons/x.png', 'ABC', 'crawl')",
    )
    .bind(entity)
    .execute(db.pool())
    .await
    .unwrap_err();

    assert_eq!(sqlstate(&err), CHECK_VIOLATION);
}

#[tokio::test]
async fn blob_key_outside_the_cleanup_prefixes_is_rejected() {
    let db = TestDb::migrated().await;
    let entity = insert_entity(db.pool(), 1, "apple.com").await.unwrap();

    for blob_key in ["icons/x.png", "favicons/", "/favicons/x.png"] {
        let err = sqlx::query(
            "INSERT INTO images (entity_id, role_id, variant_id, format, blob_key, content_sha256,
                                 origin)
             VALUES ($1, 1, 1, 'png', $2, $3, 'crawl')",
        )
        .bind(entity)
        .bind(blob_key)
        .bind(SHA256)
        .execute(db.pool())
        .await
        .unwrap_err();

        assert_eq!(sqlstate(&err), CHECK_VIOLATION, "{blob_key}");
    }
}

#[tokio::test]
async fn second_current_image_for_same_slot_is_rejected() {
    let db = TestDb::migrated().await;
    let entity = insert_entity(db.pool(), 1, "apple.com").await.unwrap();
    insert_image(db.pool(), entity, 1, 1, false).await.unwrap();

    let err = insert_image(db.pool(), entity, 1, 1, false)
        .await
        .unwrap_err();

    assert_eq!(sqlstate(&err), UNIQUE_VIOLATION);
}

#[tokio::test]
async fn superseded_duplicate_and_other_variant_are_accepted() {
    let db = TestDb::migrated().await;
    let entity = insert_entity(db.pool(), 1, "apple.com").await.unwrap();
    insert_image(db.pool(), entity, 1, 1, false).await.unwrap();

    insert_image(db.pool(), entity, 1, 1, true).await.unwrap();
    insert_image(db.pool(), entity, 1, 3, false).await.unwrap();
}

#[tokio::test]
async fn attempt_has_an_error_class_iff_it_failed() {
    let db = TestDb::migrated().await;
    let pool = db.pool();
    let entity = insert_entity(pool, 1, "apple.com").await.unwrap();
    let run = insert_job_run(pool).await;

    insert_attempt(pool, entity, run, "succeeded", None, None)
        .await
        .unwrap();
    insert_attempt(
        pool,
        entity,
        run,
        "failed",
        Some("http_status"),
        Some("404"),
    )
    .await
    .unwrap();
    insert_attempt(pool, entity, run, "failed", Some("timeout"), None)
        .await
        .unwrap();

    let rejected = [
        ("failed", None, None),
        ("failed", None, Some("404")),
        ("succeeded", Some("timeout"), None),
        ("succeeded", None, Some("404")),
        ("failed", Some(""), None),
        ("skipped", None, None),
    ];
    for (outcome, class, error) in rejected {
        let err = insert_attempt(pool, entity, run, outcome, class, error)
            .await
            .unwrap_err();
        assert_eq!(
            sqlstate(&err),
            CHECK_VIOLATION,
            "{outcome} {class:?} {error:?}"
        );
    }
}

#[tokio::test]
async fn attempt_error_over_500_chars_is_rejected() {
    let db = TestDb::migrated().await;
    let pool = db.pool();
    let entity = insert_entity(pool, 1, "apple.com").await.unwrap();
    let run = insert_job_run(pool).await;

    let err = insert_attempt(
        pool,
        entity,
        run,
        "failed",
        Some("http_status"),
        Some(&"x".repeat(501)),
    )
    .await
    .unwrap_err();

    assert_eq!(sqlstate(&err), CHECK_VIOLATION);
}

#[tokio::test]
async fn attempt_for_unknown_run_is_rejected() {
    let db = TestDb::migrated().await;
    let entity = insert_entity(db.pool(), 1, "apple.com").await.unwrap();

    let err = insert_attempt(db.pool(), entity, 99, "succeeded", None, None)
        .await
        .unwrap_err();

    assert_eq!(sqlstate(&err), FOREIGN_KEY_VIOLATION);
}

#[tokio::test]
async fn demand_is_one_row_per_caller_with_a_name() {
    let db = TestDb::migrated().await;
    let pool = db.pool();
    let entity = insert_entity(pool, 1, "apple.com").await.unwrap();
    insert_demand(pool, entity, "merino-manifest")
        .await
        .unwrap();
    insert_demand(pool, entity, "operator").await.unwrap();

    let duplicate = insert_demand(pool, entity, "merino-manifest")
        .await
        .unwrap_err();
    let empty = insert_demand(pool, entity, "").await.unwrap_err();

    assert_eq!(sqlstate(&duplicate), UNIQUE_VIOLATION);
    assert_eq!(sqlstate(&empty), CHECK_VIOLATION);
}

#[tokio::test]
async fn deleting_an_entity_deletes_its_images_attempts_and_demand() {
    let db = TestDb::migrated().await;
    let entity = insert_entity(db.pool(), 1, "apple.com").await.unwrap();
    insert_image(db.pool(), entity, 1, 1, false).await.unwrap();
    insert_image(db.pool(), entity, 1, 1, true).await.unwrap();
    let run = insert_job_run(db.pool()).await;
    insert_attempt(db.pool(), entity, run, "succeeded", None, None)
        .await
        .unwrap();
    insert_demand(db.pool(), entity, "merino-manifest")
        .await
        .unwrap();

    sqlx::query("DELETE FROM entities WHERE id = $1")
        .bind(entity)
        .execute(db.pool())
        .await
        .unwrap();

    assert_eq!(count(db.pool(), "SELECT count(*) FROM images").await, 0);
    assert_eq!(
        count(db.pool(), "SELECT count(*) FROM fetch_attempts").await,
        0
    );
    assert_eq!(
        count(db.pool(), "SELECT count(*) FROM entity_demand").await,
        0
    );
}

#[tokio::test]
async fn update_sets_updated_at() {
    let db = TestDb::migrated().await;
    let pool = db.pool();
    let entity = insert_entity(pool, 1, "apple.com").await.unwrap();
    // An UPDATE that sets an old `updated_at` by hand: the trigger must replace it with `now()`.
    sqlx::query("UPDATE entities SET updated_at = '2000-01-01' WHERE id = $1")
        .bind(entity)
        .execute(pool)
        .await
        .unwrap();

    let updated_recently: bool = sqlx::query_scalar(
        "SELECT updated_at > now() - interval '1 minute' FROM entities WHERE id = $1",
    )
    .bind(entity)
    .fetch_one(pool)
    .await
    .unwrap();

    assert!(updated_recently, "the trigger didn't override updated_at");
}

// Startup checks

#[tokio::test]
async fn migrated_database_passes_startup_checks() {
    let db = TestDb::migrated().await;

    db::check_startup(db.pool()).await.unwrap();
}

#[tokio::test]
async fn unmigrated_database_fails_with_both_versions() {
    let db = TestDb::start().await;
    let expected = MIGRATOR.iter().map(|m| m.version).max().unwrap();

    let err = db::check_schema(db.pool()).await.unwrap_err();

    assert!(
        matches!(err, StartupError::SchemaBehind { applied: None, expected: e, .. } if e == expected),
        "{err:?}"
    );
    let message = err.to_string();
    assert!(message.contains("version none"), "{message}");
    assert!(message.contains(&expected.to_string()), "{message}");
}

#[tokio::test]
async fn database_one_migration_behind_fails() {
    let db = TestDb::start().await;
    let versions: Vec<i64> = MIGRATOR.iter().map(|m| m.version).collect();
    let [.., previous, latest] = versions[..] else {
        panic!("expected at least two migrations");
    };
    MIGRATOR.run_to(previous, db.pool()).await.unwrap();

    let err = db::check_schema(db.pool()).await.unwrap_err();

    assert!(
        matches!(
            &err,
            StartupError::SchemaBehind { applied: Some(a), expected, missing }
                if *a == previous && *expected == latest && *missing == [latest]
        ),
        "{err:?}"
    );
}

#[tokio::test]
async fn database_ahead_of_the_binary_passes() {
    let db = TestDb::migrated().await;
    sqlx::query(
        "INSERT INTO _sqlx_migrations
             (version, description, success, checksum, execution_time)
         VALUES (99991231000000, 'from a newer release', true, '\\x00', 0)",
    )
    .execute(db.pool())
    .await
    .unwrap();

    db::check_schema(db.pool()).await.unwrap();
}

#[tokio::test]
async fn kind_without_row_fails_lookup_check() {
    let db = TestDb::migrated().await;
    sqlx::query("DELETE FROM kinds WHERE name = 'sports'")
        .execute(db.pool())
        .await
        .unwrap();

    let err = db::check_lookup_tables(db.pool()).await.unwrap_err();

    assert_eq!(
        err.to_string(),
        "lookup tables don't match the binary: \
         kinds: missing rows (3, sports); rows without a variant none"
    );
}

#[tokio::test]
async fn row_without_variant_fails_lookup_check() {
    let db = TestDb::migrated().await;
    sqlx::query("INSERT INTO image_roles (id, name, description) VALUES (3, 'banner', 'test')")
        .execute(db.pool())
        .await
        .unwrap();

    let err = db::check_lookup_tables(db.pool()).await.unwrap_err();

    let StartupError::LookupTables(mismatches) = err else {
        panic!("expected LookupTables, got {err:?}");
    };
    assert_eq!(mismatches.len(), 1);
    assert_eq!(mismatches[0].table, "image_roles");
    assert_eq!(mismatches[0].unexpected, vec![(3, "banner".to_owned())]);
}

// Repositories

#[tokio::test]
async fn find_by_uri_returns_none_for_unknown_entity() {
    let db = TestDb::migrated().await;
    let repo = EntityRepo::new(db.pool().clone());

    let found = repo
        .find_by_uri(&"domain:apple.com".parse().unwrap())
        .await
        .unwrap();

    assert_eq!(found, None);
}

#[tokio::test]
async fn register_inserts_once_and_returns_the_same_entity() {
    let db = TestDb::migrated().await;
    let repo = EntityRepo::new(db.pool().clone());
    let uri: Uri = "airline:dl".parse().unwrap();

    let first = repo.register(&uri).await.unwrap();
    let second = repo.register(&uri).await.unwrap();
    let found = repo.find_by_uri(&uri).await.unwrap().unwrap();

    assert_eq!(first, second);
    assert_eq!(first, found);
    assert_eq!(first.uri.kind(), Kind::Airline);
    assert_eq!(first.uri.key(), "DL");
    assert_eq!(count(db.pool(), "SELECT count(*) FROM entities").await, 1);
}

#[tokio::test]
async fn register_schedules_fetched_kinds_only() {
    let db = TestDb::migrated().await;
    let repo = EntityRepo::new(db.pool().clone());

    let domain = repo
        .register(&"domain:apple.com".parse().unwrap())
        .await
        .unwrap();
    let airline = repo.register(&"airline:dl".parse().unwrap()).await.unwrap();

    assert!(domain.next_attempt_at.is_some());
    assert_eq!(airline.next_attempt_at, None);
}

#[tokio::test]
async fn current_for_entity_skips_superseded_images() {
    let db = TestDb::migrated().await;
    let entity = insert_entity(db.pool(), 1, "apple.com").await.unwrap();
    let current = insert_image(db.pool(), entity, 1, 3, false).await.unwrap();
    insert_image(db.pool(), entity, 1, 3, true).await.unwrap();

    let images = ImageRepo::new(db.pool().clone())
        .current_for_entity(EntityId(entity))
        .await
        .unwrap();

    assert_eq!(images.len(), 1);
    let image = &images[0];
    assert_eq!(image.id.0, current);
    assert_eq!(image.role, Role::Icon);
    assert_eq!(image.variant, Variant::Dark);
    assert_eq!(image.format, Format::Png);
    assert_eq!(image.origin, Origin::Crawl);
    assert_eq!(image.superseded_at, None);
}

#[derive(Serialize)]
struct Stats {
    selected: u32,
}

#[tokio::test]
async fn job_run_finishes_once_with_its_stats() {
    let db = TestDb::migrated().await;
    let repo = JobRunRepo::new(db.pool().clone());

    let id = repo.start(Job::Scraper).await.unwrap();
    repo.finish(id, RunOutcome::Succeeded, &Stats { selected: 3 })
        .await
        .unwrap();
    let again = repo
        .finish(id, RunOutcome::Failed, &Stats { selected: 0 })
        .await
        .unwrap_err();

    assert!(matches!(again, DbError::JobRunNotRunning(_)), "{again:?}");
    let (status, selected): (String, i64) =
        sqlx::query_as("SELECT status, (stats ->> 'selected')::bigint FROM job_runs")
            .fetch_one(db.pool())
            .await
            .unwrap();
    assert_eq!(status, "succeeded");
    assert_eq!(selected, 3);
}

#[tokio::test]
async fn unreadable_row_fails_loudly() {
    let db = TestDb::migrated().await;
    let pool = db.pool();
    let entity = insert_entity(pool, 1, "apple.com").await.unwrap();
    // A format a newer release could write; this binary has no variant for it.
    sqlx::query("ALTER TABLE images DROP CONSTRAINT images_format_check")
        .execute(pool)
        .await
        .unwrap();
    sqlx::query(
        "INSERT INTO images (entity_id, role_id, variant_id, format, blob_key, content_sha256,
                             origin)
         VALUES ($1, 1, 1, 'avif', 'favicons/x.avif', $2, 'crawl')",
    )
    .bind(entity)
    .bind(SHA256)
    .execute(pool)
    .await
    .unwrap();

    let err = ImageRepo::new(pool.clone())
        .current_for_entity(EntityId(entity))
        .await
        .unwrap_err();

    assert!(matches!(err, DbError::CorruptRow(_)), "{err:?}");
}
