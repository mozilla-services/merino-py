CREATE TABLE job_runs (
    id           BIGINT      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job          TEXT        NOT NULL,                 -- scraper | sync | import | cleanup
    started_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at  TIMESTAMPTZ,
    status       TEXT        NOT NULL DEFAULT 'running'
                             CHECK (status IN ('running', 'succeeded', 'failed')),
    -- Counters of one run. Each job serializes its own Rust struct, so a new counter needs no
    -- migration.
    stats        JSONB
);
