-- Audit records. Results live in the LangGraph checkpoint tables (managed by the saver's own
-- setup()); this table only tracks lifecycle state, which the runner changes with
-- compare-and-set UPDATEs.
CREATE TABLE audits (
    id          text        PRIMARY KEY,
    status      text        NOT NULL DEFAULT 'queued'
                            CHECK (status IN ('queued', 'running', 'waiting_for_user', 'done', 'failed')),
    language    text        NOT NULL,
    disco_hint  text,
    image_key   text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now()
);

-- The sweeper scans by age.
CREATE INDEX audits_updated_at_idx ON audits (updated_at);
