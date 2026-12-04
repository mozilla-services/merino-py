//! Command-line interface. Every Deployment, CronJob and Job runs the same binary with a
//! different subcommand.

use anyhow::Context as _;
use clap::{Parser, Subcommand};
use sqlx::PgPool;

use crate::{config::Config, infra::db};

#[derive(Debug, Parser)]
#[command(
    version,
    about = "Embroidery, Mozilla's image service for Firefox favicons and logos"
)]
pub struct Cli {
    #[command(subcommand)]
    pub command: Command,
}

#[derive(Debug, Subcommand)]
pub enum Command {
    /// Run the HTTP API.
    Serve,
    /// Apply pending database migrations and exit. Runs as a Job before each rollout.
    Migrate,
}

/// Runs the selected command to completion.
///
/// # Errors
///
/// Returns the command's error, which `main` logs and maps it to a failing exit code.
pub async fn dispatch(cli: Cli, config: Config) -> anyhow::Result<()> {
    match cli.command {
        Command::Serve => {
            let db = open_checked(&config).await?;
            crate::run_server(config, db).await
        }
        Command::Migrate => migrate(&config).await,
    }
}

/// Connects and checks that the schema and lookup tables match this binary, for every command
/// except `migrate`. The API, the CronJobs and the import share the database, and none of them
/// migrates it: an hourly scrape that starts during a rollout must not be the process that does.
async fn open_checked(config: &Config) -> anyhow::Result<PgPool> {
    let pool = db::connect(&config.database)
        .await
        .context("failed to connect to PostgreSQL")?;
    db::check_startup(&pool)
        .await
        .context("the database isn't ready for this binary")?;
    Ok(pool)
}

async fn migrate(config: &Config) -> anyhow::Result<()> {
    let pool = db::connect(&config.database)
        .await
        .context("failed to connect to PostgreSQL")?;
    db::migrate(&pool)
        .await
        .context("failed to apply migrations")?;
    let version = db::MIGRATOR.iter().map(|m| m.version).max();
    tracing::info!(version, "database schema is up to date");
    Ok(())
}

#[cfg(test)]
mod tests {
    use clap::CommandFactory as _;

    use super::Cli;

    #[test]
    fn cli_definition_is_valid() {
        Cli::command().debug_assert();
    }
}
