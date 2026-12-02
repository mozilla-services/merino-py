CREATE TABLE entities (
    id                 BIGINT      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind_id            SMALLINT    NOT NULL REFERENCES kinds (id),
    -- Normalized by `domain::Uri`; the URI is `kinds.name || ':' || key`. The CHECK guards against
    -- a writer that bypasses `Uri`.
    key                TEXT        NOT NULL CHECK (key <> ''),
    display_name       TEXT,                              -- 'Delta Air Lines'; NULL for domains
    attrs              JSONB       NOT NULL DEFAULT '{}', -- domain: {"title": …, "final_url": …}

    -- Fetch state. next_attempt_at IS NULL means "never fetched automatically" (curated kinds).
    status             TEXT        NOT NULL DEFAULT 'pending'
                                   CHECK (status IN ('pending', 'ready', 'unavailable')),
    next_attempt_at    TIMESTAMPTZ DEFAULT now(),
    failure_count      INT         NOT NULL DEFAULT 0 CHECK (failure_count >= 0),
    last_error         TEXT,

    -- Demand: who asked, and when someone last asked.
    requested_by       TEXT[]      NOT NULL DEFAULT '{}', -- caller names, e.g. 'merino-manifest'
    last_requested_at  TIMESTAMPTZ,

    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- Set by the trigger in 20261110000400_updated_at_trigger.sql.
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT now(),

    -- Also the index for lookups by URI.
    UNIQUE (kind_id, key)
);

CREATE INDEX entities_due ON entities (next_attempt_at) WHERE next_attempt_at IS NOT NULL;

CREATE TABLE images (
    id              BIGINT      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    entity_id       BIGINT      NOT NULL REFERENCES entities (id) ON DELETE CASCADE,
    role_id         SMALLINT    NOT NULL REFERENCES image_roles (id),
    variant_id      SMALLINT    NOT NULL REFERENCES image_variants (id),
    format          TEXT        NOT NULL
                                CHECK (format IN ('png', 'svg', 'ico', 'webp', 'jpeg')),
    width           INT         CHECK (width > 0),
    height          INT         CHECK (height > 0),
    -- 'favicons/<sha256>_<len>.<format>', or a hand-chosen name under logos/ for imported logos.
    -- The cleanup job lists only these two prefixes, so a row pointing anywhere else would keep its
    -- blob forever without anyone noticing.
    blob_key        TEXT        NOT NULL CHECK (blob_key ~ '^(favicons|logos)/.+'),
    content_sha256  TEXT        NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    origin          TEXT        NOT NULL
                                CHECK (origin IN ('crawl', 'override', 'import', 'upload')),
    source_url      TEXT,                                   -- where the bytes came from
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    superseded_at   TIMESTAMPTZ                             -- NULL = current; deleted after grace
);

-- At most one current image per role, variant and format: a current png icon and a current svg
-- icon may coexist, two current png icons may not.
CREATE UNIQUE INDEX images_current ON images (entity_id, role_id, variant_id, format)
    WHERE superseded_at IS NULL;

-- images_current covers current rows only. This one covers the cascade from entities and the
-- history of superseded images.
CREATE INDEX images_entity ON images (entity_id);

CREATE INDEX images_blob_key ON images (blob_key);
