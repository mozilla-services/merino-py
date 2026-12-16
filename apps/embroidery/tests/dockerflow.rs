//! Dockerflow endpoints through the full router and middleware stack.

#![allow(
    clippy::unwrap_used,
    reason = "test helpers panic on unexpected failures"
)]

mod common;

use std::time::Duration;

use axum::{
    Router,
    body::Body,
    http::{Request, StatusCode, header},
};
use common::TestDb;
use embroidery::{api::AppState, router};
use http_body_util::BodyExt as _;
use serde_json::{Value, json};
use sqlx::postgres::PgPoolOptions;
use tower::ServiceExt as _;

/// A router whose pool points at a closed port: every database check fails at once, and the
/// endpoints that don't touch the database need no container.
fn app() -> Router {
    let unreachable = PgPoolOptions::new()
        .acquire_timeout(Duration::from_secs(1))
        .connect_lazy("postgres://embroidery:embroidery@127.0.0.1:1/embroidery")
        .unwrap();
    router(AppState::new(unreachable), Duration::from_secs(5))
}

async fn get(app: Router, uri: &str) -> axum::response::Response {
    let request = Request::get(uri).body(Body::empty()).unwrap();
    app.oneshot(request).await.unwrap()
}

async fn body_json(response: axum::response::Response) -> Value {
    let bytes = response.into_body().collect().await.unwrap().to_bytes();
    serde_json::from_slice(&bytes).unwrap()
}

#[tokio::test]
async fn lbheartbeat_responds_with_empty_200() {
    let response = get(app(), "/__lbheartbeat__").await;

    assert_eq!(response.status(), StatusCode::OK);
    let body = response.into_body().collect().await.unwrap().to_bytes();
    assert!(body.is_empty());
}

#[tokio::test]
async fn heartbeat_responds_with_ok_when_database_is_reachable() {
    let db = TestDb::start().await;
    let app = router(AppState::new(db.pool().clone()), Duration::from_secs(5));

    let response = get(app, "/__heartbeat__").await;

    assert_eq!(response.status(), StatusCode::OK);
    assert_eq!(
        body_json(response).await,
        json!({ "status": "ok", "checks": { "database": "ok" } })
    );
}

#[tokio::test]
async fn heartbeat_responds_with_503_when_database_is_unreachable() {
    let response = get(app(), "/__heartbeat__").await;

    assert_eq!(response.status(), StatusCode::SERVICE_UNAVAILABLE);
    assert_eq!(
        body_json(response).await,
        json!({ "status": "error", "checks": { "database": "error" } })
    );
}

#[tokio::test]
async fn version_responds_with_embedded_version_file() {
    let response = get(app(), "/__version__").await;

    assert_eq!(response.status(), StatusCode::OK);
    assert_eq!(response.headers()[header::CONTENT_TYPE], "application/json");
    let expected: Value = serde_json::from_str(include_str!("../../../version.json")).unwrap();
    assert_eq!(body_json(response).await, expected);
}

#[tokio::test]
async fn generates_and_returns_request_id() {
    let response = get(app(), "/__lbheartbeat__").await;

    let request_id = response.headers()["x-request-id"].to_str().unwrap();
    assert_eq!(request_id.len(), 36, "expected a UUID, got {request_id}");
}

#[tokio::test]
async fn propagates_incoming_request_id() {
    let request = Request::get("/__lbheartbeat__")
        .header("x-request-id", "from-the-load-balancer")
        .body(Body::empty())
        .unwrap();
    let response = app().oneshot(request).await.unwrap();

    assert_eq!(response.headers()["x-request-id"], "from-the-load-balancer");
}
