-- Lookup tables for entities.kind_id, images.role_id and images.variant_id.
--
-- The ids are fixed, not generated: `infra::db::lookup` maps each Rust enum variant to its id, so
-- queries bind the id directly and no read or write needs a join. The name is a label, and renaming
-- a category is an UPDATE. Every subcommand except `migrate` compares these rows with the enums at
-- startup and fails on any difference, so adding a category means a migration here and a variant
-- in Rust, shipped together.
--
-- Migrations are forward-only and must work with the previous release, because an aborted rollout
-- leaves the migrated schema in place while the old pods keep serving.

CREATE TABLE kinds (
    id                   SMALLINT    PRIMARY KEY,
    name                 TEXT        NOT NULL UNIQUE,
    description          TEXT        NOT NULL,
    -- Whether a lookup of an unknown key creates the entity: true for domains, false for curated
    -- kinds.
    registers_on_lookup  BOOLEAN     NOT NULL,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now()
);

INSERT INTO kinds (id, name, description, registers_on_lookup) VALUES
    (1, 'domain',  'A website, keyed by host name',       true),
    (2, 'airline', 'An airline, keyed by IATA code',      false),
    (3, 'sports',  'A sports team, keyed by league:team', false);

CREATE TABLE image_roles (
    id           SMALLINT PRIMARY KEY,
    name         TEXT     NOT NULL UNIQUE,
    description  TEXT     NOT NULL
);

INSERT INTO image_roles (id, name, description) VALUES
    (1, 'icon', 'A site''s favicon'),
    (2, 'logo', 'A company or team mark');

CREATE TABLE image_variants (
    id           SMALLINT PRIMARY KEY,
    name         TEXT     NOT NULL UNIQUE,
    description  TEXT     NOT NULL
);

INSERT INTO image_variants (id, name, description) VALUES
    (1, 'default', 'For any background'),
    (2, 'light',   'For light backgrounds'),
    (3, 'dark',    'For dark backgrounds');
