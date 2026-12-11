-- Fetch history and demand, kept out of `entities`: lookups record demand on every call, and the
-- scraper appends an attempt per fetch. Neither should rewrite the rows lookups read, or fire the
-- `updated_at` trigger.

-- One row per fetch. The scraper derives backoff and `unavailable` from the failures since the
-- later of the last success and `entities.backoff_reset_at`, so changing `max_attempts` applies to
-- existing entities without a backfill.
CREATE TABLE fetch_attempts (
    id            BIGINT      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    entity_id     BIGINT      NOT NULL REFERENCES entities (id) ON DELETE CASCADE,
    -- Every fetch path, `scrape --uri` included, opens a run, so an attempt always has one.
    run_id        BIGINT      NOT NULL REFERENCES job_runs (id),
    outcome       TEXT        NOT NULL CHECK (outcome IN ('succeeded', 'failed')),
    -- The scraper's error class, which the unavailable report groups by, and a detail without
    -- response bodies.
    error_class   TEXT        CHECK (error_class <> ''),
    error         TEXT        CHECK (length(error) <= 500),
    attempted_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- A failure always has a class; a success has neither class nor detail.
    CHECK ((outcome = 'failed') = (error_class IS NOT NULL)),
    CHECK (outcome = 'failed' OR error IS NULL)
);

-- History of one entity, and the failures since its last success.
CREATE INDEX fetch_attempts_entity ON fetch_attempts (entity_id, attempted_at DESC);
-- The attempts of one run, and deleting old runs without a sequential scan for the FK check.
CREATE INDEX fetch_attempts_run ON fetch_attempts (run_id);

-- One row per entity and caller, not per request: the scraper needs the latest request for the
-- demand TTL, and the report needs which callers use an image. A log would grow by every lookup
-- batch and need its own retention.
CREATE TABLE entity_demand (
    entity_id           BIGINT      NOT NULL REFERENCES entities (id) ON DELETE CASCADE,
    requested_by        TEXT        NOT NULL CHECK (requested_by <> ''),  -- e.g. 'merino-manifest'
    first_requested_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_requested_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (entity_id, requested_by)
);
