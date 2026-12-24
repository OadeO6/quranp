-- The layout of a Postgres queue that stays fast: jobs that wait or run live in
-- small tables; finished jobs and events go to tables split by month, which are
-- never deleted from row by row.
--
-- A later migration that needs longer than the usual time limit for statements
-- begins with SET LOCAL statement_timeout = 0.
--
-- No statement here or in the queries calls now(): every time comes from the
-- server's clock, so that the rules can be tested by moving it.

-- +goose Up

CREATE TABLE credential (
    name         text        NOT NULL,
    role         text        NOT NULL CHECK (role IN ('client', 'worker')),
    key_hash     bytea       NOT NULL UNIQUE,
    created_at   timestamptz NOT NULL,
    withdrawn_at timestamptz,
    PRIMARY KEY (role, name)
);

-- One row for each time a worker program started and said hello.
CREATE TABLE worker_session (
    id           bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    worker       text        NOT NULL,
    session      text        NOT NULL,
    pools        text[]      NOT NULL,
    slots        integer     NOT NULL,
    max_size     double precision,
    build        text,
    state        text        NOT NULL CHECK (state IN ('live', 'lost', 'gone')),
    hello_at     timestamptz NOT NULL,
    last_seen_at timestamptz NOT NULL,
    UNIQUE (worker, session)
) WITH (fillfactor = 70, autovacuum_vacuum_scale_factor = 0.02, autovacuum_vacuum_threshold = 200);

-- Jobs that wait or run, and nothing else.
CREATE TABLE job_active (
    id               bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    public_id        text        NOT NULL UNIQUE,
    kind             text        NOT NULL,
    key              text        NOT NULL,
    state            text        NOT NULL CHECK (state IN ('waiting', 'given', 'running')),
    pool             text        NOT NULL,
    fairness_key     text,
    size             double precision,
    input            json        NOT NULL,
    traceparent      text,
    created_at       timestamptz NOT NULL,
    queued_at        timestamptz NOT NULL,
    expires_at       timestamptz,
    next_try_at      timestamptz,
    tries            integer     NOT NULL DEFAULT 0,
    lost_free_used   integer     NOT NULL DEFAULT 0,
    -- Counts the changes told to the holders.
    sequence         integer     NOT NULL DEFAULT 0,
    -- The attempt number only ever grows, through reruns too, so a call about an
    -- old attempt can never be taken for one about the current attempt.
    attempt          integer     NOT NULL DEFAULT 0,
    session_id       bigint      REFERENCES worker_session (id),
    given_at         timestamptz,
    started_at       timestamptz,
    last_mark_at     timestamptz,
    last_mark_number integer     NOT NULL DEFAULT 0,
    progress         json,
    stop_reason      text        CHECK (stop_reason IN ('released', 'stuck', 'time_limit')),
    stop_asked_at    timestamptz,
    CONSTRAINT waiting_has_no_worker CHECK ((state = 'waiting') = (session_id IS NULL)),
    CONSTRAINT running_has_started CHECK ((state = 'running') = (started_at IS NOT NULL)),
    CONSTRAINT stop_is_whole CHECK ((stop_reason IS NULL) = (stop_asked_at IS NULL))
) WITH (fillfactor = 70, autovacuum_vacuum_scale_factor = 0.02, autovacuum_vacuum_threshold = 200);

-- The same key is never two jobs.
CREATE UNIQUE INDEX job_active_key ON job_active (kind, key);
CREATE INDEX job_active_queue ON job_active (pool, queued_at, id) WHERE state = 'waiting';
CREATE INDEX job_active_session ON job_active (session_id) WHERE session_id IS NOT NULL;
CREATE INDEX job_active_expiry ON job_active (expires_at) WHERE state = 'waiting' AND expires_at IS NOT NULL;

-- Who asked for an active job. One that let go stays on record, so that a late
-- repeat of its enqueue is recognised.
CREATE TABLE job_holder (
    job_id      bigint      NOT NULL REFERENCES job_active (id) ON DELETE CASCADE,
    holder      text        NOT NULL,
    since       timestamptz NOT NULL,
    released_at timestamptz,
    PRIMARY KEY (job_id, holder)
) WITH (autovacuum_vacuum_scale_factor = 0.02, autovacuum_vacuum_threshold = 200);

-- The attempts of active jobs. They move to the history with their job.
CREATE TABLE job_attempt (
    job_id          bigint      NOT NULL REFERENCES job_active (id) ON DELETE CASCADE,
    number          integer     NOT NULL,
    worker          text        NOT NULL,
    state           text        NOT NULL
        CHECK (state IN (
            'given', 'running', 'done', 'failed', 'stuck', 'cancelled', 'handed_back', 'lost'
        )),
    given_at        timestamptz NOT NULL,
    started_at      timestamptz,
    ended_at        timestamptz,
    failure_reason  text,
    failure_message text,
    PRIMARY KEY (job_id, number)
) WITH (fillfactor = 70, autovacuum_vacuum_scale_factor = 0.02, autovacuum_vacuum_threshold = 200);

-- Finished jobs, whole: with their holders and attempts.
CREATE TABLE job_history (
    id              bigint      NOT NULL,
    public_id       text        NOT NULL,
    kind            text        NOT NULL,
    key             text        NOT NULL,
    state           text        NOT NULL CHECK (state IN ('done', 'failed', 'cancelled')),
    pool            text        NOT NULL,
    fairness_key    text,
    size            double precision,
    input           json        NOT NULL,
    result          json,
    failure_reason  text,
    failure_message text,
    progress        json,
    holders         text[]      NOT NULL,
    released        text[]      NOT NULL,
    attempts        jsonb       NOT NULL,
    attempt         integer     NOT NULL,
    sequence        integer     NOT NULL,
    traceparent     text,
    created_at      timestamptz NOT NULL,
    queued_at       timestamptz NOT NULL,
    given_at        timestamptz,
    started_at      timestamptz,
    finished_at     timestamptz NOT NULL,
    PRIMARY KEY (id, finished_at)
) PARTITION BY RANGE (finished_at);

CREATE INDEX job_history_public_id ON job_history (public_id);
CREATE INDEX job_history_key ON job_history (kind, key, finished_at DESC);
CREATE INDEX job_history_failed ON job_history (finished_at DESC, id DESC) WHERE state = 'failed';

-- Holders who asked for a job after it was done. A result that is reused often
-- has many, so they aren't kept in the job's own row.
CREATE TABLE job_history_holder (
    job_id      bigint      NOT NULL,
    finished_at timestamptz NOT NULL,
    holder      text        NOT NULL,
    since       timestamptz NOT NULL,
    PRIMARY KEY (job_id, holder, finished_at)
) PARTITION BY RANGE (finished_at);

-- Everything that happened to each job.
CREATE TABLE job_event (
    id          bigint      GENERATED ALWAYS AS IDENTITY,
    job_id      bigint      NOT NULL,
    attempt     integer     NOT NULL,
    kind        text        NOT NULL,
    at          timestamptz NOT NULL,
    data        json        NOT NULL,
    PRIMARY KEY (id, at)
) PARTITION BY RANGE (at);

CREATE INDEX job_event_job ON job_event (job_id, id);

-- Events the project hasn't received yet, written with the change they report.
CREATE TABLE outbox (
    id          bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id    text        NOT NULL UNIQUE,
    job_id      bigint      NOT NULL,
    body        json        NOT NULL,
    traceparent text,
    created_at  timestamptz NOT NULL,
    tries       integer     NOT NULL DEFAULT 0,
    next_try_at timestamptz NOT NULL
) WITH (fillfactor = 70, autovacuum_vacuum_scale_factor = 0.02, autovacuum_vacuum_threshold = 200);

CREATE INDEX outbox_job ON outbox (job_id, id);
CREATE INDEX outbox_due ON outbox (next_try_at, id);

-- When each fairness key of a placed pool was last served; higher is later.
CREATE TABLE turn (
    pool         text        NOT NULL,
    fairness_key text        NOT NULL,
    served       bigint      NOT NULL GENERATED ALWAYS AS IDENTITY,
    served_at    timestamptz NOT NULL,
    PRIMARY KEY (pool, fairness_key)
) WITH (fillfactor = 70, autovacuum_vacuum_scale_factor = 0.02, autovacuum_vacuum_threshold = 200);

-- +goose Down

DROP TABLE turn, outbox, job_event, job_history_holder, job_history, job_attempt, job_holder, job_active, worker_session, credential;
