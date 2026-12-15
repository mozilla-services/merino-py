//! Batch jobs, as `job_runs` records them.

named_enum! {
    /// A batch command that records its runs.
    pub enum Job ("job") {
        Scraper => "scraper",
        Sync => "sync",
        Import => "import",
        Cleanup => "cleanup",
    }
}

named_enum! {
    /// How a finished run ended. A run that hasn't finished is `running` in the database, which
    /// is never a value a caller passes.
    pub enum RunOutcome ("run outcome") {
        Succeeded => "succeeded",
        Failed => "failed",
    }
}
