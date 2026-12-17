CREATE TABLE sources(
    source text PRIMARY KEY, upload text UNIQUE REFERENCES uploads,
    expected text NOT NULL, duration bigint NOT NULL,
    can_read boolean NOT NULL DEFAULT true, can_render boolean NOT NULL DEFAULT true, version int NOT NULL DEFAULT 1
);
CREATE TABLE revisions(
    id text PRIMARY KEY, snapshot jsonb NOT NULL, refs jsonb NOT NULL,
    request_key text, edit jsonb, receipt jsonb
);
CREATE TABLE exports(
    id text PRIMARY KEY, revision text REFERENCES revisions, plan text UNIQUE,
    request_key text UNIQUE NOT NULL, request jsonb NOT NULL,
    snapshot jsonb NOT NULL, refs jsonb NOT NULL,
    epoch int NOT NULL DEFAULT 0, deadline timestamptz,
    seq int NOT NULL DEFAULT 1, state text NOT NULL DEFAULT 'queued',
    stage text NOT NULL DEFAULT 'render', code text,
    evidence jsonb, result bytea, digest text
);
