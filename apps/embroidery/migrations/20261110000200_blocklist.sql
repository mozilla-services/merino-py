CREATE TABLE blocklist (
    kind_id     SMALLINT    NOT NULL REFERENCES kinds (id),
    pattern     TEXT        NOT NULL,
    match_mode  TEXT        NOT NULL CHECK (match_mode IN ('exact', 'label')),
    reason      TEXT        NOT NULL,
    added_by    TEXT        NOT NULL,
    added_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (kind_id, pattern, match_mode)
);
