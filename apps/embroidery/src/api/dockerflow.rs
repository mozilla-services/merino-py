//! Dockerflow endpoints (<https://github.com/mozilla-services/Dockerflow>).

use std::time::Duration;

use axum::{Json, extract::State, http::StatusCode, http::header, response::IntoResponse};
use serde::Serialize;

use super::AppState;
use crate::infra::db;

/// Time the database check may take. Below the readiness probe's `timeoutSeconds`, so a slow
/// database marks the pod unready with a 503 instead of a probe timeout.
const CHECK_TIMEOUT: Duration = Duration::from_secs(2);

/// `GET /__lbheartbeat__`: liveness. Checks no backend, so that a slow dependency can't make
/// Kubernetes restart healthy pods.
pub(super) async fn lbheartbeat() {}

#[derive(Serialize)]
pub(super) struct Heartbeat {
    status: Status,
    checks: Checks,
}

/// One field per backend, named as Dockerflow reports it.
#[derive(Serialize)]
struct Checks {
    database: Status,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
enum Status {
    Ok,
    Error,
}

/// `GET /__heartbeat__`: readiness. Responds with 503 while PostgreSQL is unreachable, so the load
/// balancer stops routing to this pod.
pub(super) async fn heartbeat(State(state): State<AppState>) -> (StatusCode, Json<Heartbeat>) {
    let database = match tokio::time::timeout(CHECK_TIMEOUT, db::ping(state.db())).await {
        Ok(Ok(())) => Status::Ok,
        Ok(Err(err)) => {
            tracing::warn!(error = %err, "heartbeat: database check failed");
            Status::Error
        }
        Err(_) => {
            tracing::warn!(
                timeout_ms = CHECK_TIMEOUT.as_millis(),
                "heartbeat: database check timed out"
            );
            Status::Error
        }
    };
    let code = match database {
        Status::Ok => StatusCode::OK,
        Status::Error => StatusCode::SERVICE_UNAVAILABLE,
    };
    (
        code,
        Json(Heartbeat {
            status: database,
            checks: Checks { database },
        }),
    )
}

/// The repository's `version.json`, embedded at compile time. CI overwrites the committed
/// placeholder with the build's commit and run URL before it builds the image, so the binary
/// reports the build it came from, and a missing file fails compilation instead of a request.
const VERSION_JSON: &str = include_str!(concat!(env!("CARGO_MANIFEST_DIR"), "/../../version.json"));

/// `GET /__version__`: the `version.json` embedded at build time.
pub(super) async fn version() -> impl IntoResponse {
    ([(header::CONTENT_TYPE, "application/json")], VERSION_JSON)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Runs against the file CI generates, so a malformed `version.json` fails the build
    /// instead of reaching `/__version__`.
    #[test]
    fn embedded_version_is_json_object() {
        let value: serde_json::Value = serde_json::from_str(VERSION_JSON).unwrap();

        for key in ["source", "version", "commit", "build"] {
            assert!(
                value[key].is_string(),
                "{key} missing or not a string in {value}"
            );
        }
    }
}
