CREATE TABLE sessions(token_hash text PRIMARY KEY, owner text NOT NULL);
CREATE TABLE uploads(
    id text PRIMARY KEY, owner text NOT NULL, project text NOT NULL,
    size int NOT NULL CHECK(size BETWEEN 1 AND 1048576), digest text NOT NULL,
    state text NOT NULL DEFAULT 'open', current_job text, original bytea
);
CREATE TABLE parts(
    upload text REFERENCES uploads, n int NOT NULL, digest text NOT NULL,
    data bytea NOT NULL, PRIMARY KEY(upload,n)
);
CREATE TABLE jobs(
    id text PRIMARY KEY, upload text NOT NULL REFERENCES uploads,
    parent text UNIQUE REFERENCES jobs, request_key text NOT NULL, body_hash text NOT NULL,
    state text NOT NULL DEFAULT 'queued', stage text NOT NULL,
    upload_state text NOT NULL, seq int NOT NULL DEFAULT 1,
    epoch int NOT NULL DEFAULT 0, deadline timestamptz, error jsonb, asset text
);
CREATE UNIQUE INDEX one_import ON jobs(upload) WHERE parent IS NULL;
CREATE TABLE assets(
    id text PRIMARY KEY, upload text UNIQUE NOT NULL REFERENCES uploads,
    verification text NOT NULL DEFAULT 'pending', error jsonb,
    epoch int NOT NULL DEFAULT 0, deadline timestamptz
);
