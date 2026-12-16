//! Adapters to external systems: PostgreSQL (`db`), GCS (`blob`) and the outbound HTTP client.
//!
//! May depend on `domain` and `config`. All SQL lives in `infra::db`.

pub mod db;
