-- ALForce SQLite domain store schema (v5).
-- Single global database at <repo>/.alforce/state.db (WAL mode, foreign_keys=ON).

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS corpus (
    name               TEXT PRIMARY KEY,
    target_dir         TEXT NOT NULL DEFAULT '',
    origin_fingerprint TEXT NOT NULL DEFAULT '',
    origin_ok          INTEGER NOT NULL DEFAULT 0,
    updated            TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS stems (
    corpus       TEXT NOT NULL,
    stem         TEXT NOT NULL,
    status       TEXT NOT NULL,
    fix_attempts INTEGER NOT NULL DEFAULT 0,
    sort_order   INTEGER NOT NULL DEFAULT 0,
    updated      TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (corpus, stem),
    FOREIGN KEY (corpus) REFERENCES corpus(name) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_stems_corpus_order
    ON stems (corpus, sort_order, stem);

CREATE TABLE IF NOT EXISTS todo (
    id           TEXT PRIMARY KEY,
    status       TEXT NOT NULL,
    kind         TEXT NOT NULL,
    stem         TEXT NOT NULL DEFAULT '',
    test         TEXT NOT NULL DEFAULT '',
    fail_type    TEXT NOT NULL DEFAULT 'OTHER',
    configs_json TEXT NOT NULL DEFAULT '[]',
    log_path     TEXT NOT NULL DEFAULT '',
    created      TEXT NOT NULL DEFAULT '',
    retries      INTEGER NOT NULL DEFAULT 0,
    body         TEXT NOT NULL DEFAULT '',
    corpus       TEXT NOT NULL DEFAULT '',
    stage        TEXT NOT NULL DEFAULT '',
    updated      TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_todo_status
    ON todo (status, id);

CREATE TABLE IF NOT EXISTS units (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    unit_key           TEXT NOT NULL,
    workflow_id        TEXT NOT NULL DEFAULT '',
    run_id             TEXT NOT NULL DEFAULT '',
    parent_workflow_id TEXT NOT NULL DEFAULT '',
    parent_unit_key    TEXT NOT NULL DEFAULT '',
    corpus             TEXT NOT NULL DEFAULT '',
    stage              TEXT NOT NULL DEFAULT '',
    kind               TEXT NOT NULL DEFAULT '',
    status             TEXT NOT NULL DEFAULT '',
    outcome            TEXT NOT NULL DEFAULT '',
    attempt            INTEGER NOT NULL DEFAULT 0,
    result_json        TEXT NOT NULL DEFAULT '{}',
    git_commit         TEXT NOT NULL DEFAULT '',
    agent_pgid         INTEGER,
    agent_started      TEXT NOT NULL DEFAULT '',
    started            TEXT NOT NULL DEFAULT '',
    finished           TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_units_key
    ON units (unit_key, id DESC);

CREATE INDEX IF NOT EXISTS idx_units_workflow
    ON units (workflow_id, run_id, id);

CREATE INDEX IF NOT EXISTS idx_units_corpus_stage
    ON units (corpus, stage, id);

CREATE INDEX IF NOT EXISTS idx_units_status
    ON units (status);

CREATE TABLE IF NOT EXISTS events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          TEXT NOT NULL,
    run_id      TEXT NOT NULL DEFAULT '',
    workflow_id TEXT NOT NULL DEFAULT '',
    unit_key    TEXT NOT NULL DEFAULT '',
    span        TEXT NOT NULL DEFAULT '',
    kind        TEXT NOT NULL,
    data_json   TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_events_run
    ON events (run_id, id);

CREATE INDEX IF NOT EXISTS idx_events_workflow
    ON events (workflow_id, id);

CREATE INDEX IF NOT EXISTS idx_events_kind
    ON events (kind, id);

CREATE TABLE IF NOT EXISTS bisect_state (
    corpus               TEXT PRIMARY KEY,
    clean_json           TEXT NOT NULL DEFAULT '[]',
    suspect_json         TEXT NOT NULL DEFAULT '[]',
    bad_json             TEXT NOT NULL DEFAULT '[]',
    pending_json         TEXT NOT NULL DEFAULT '[]',
    batch_queue_json     TEXT NOT NULL DEFAULT '[]',
    layer_queue_json     TEXT NOT NULL DEFAULT '[]',
    timeout_retried_json TEXT NOT NULL DEFAULT '[]',
    cur_converted_json   TEXT,
    bisect_log_seq       INTEGER NOT NULL DEFAULT 0,
    all_cpp_probe_passed INTEGER NOT NULL DEFAULT 0,
    updated              TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS bench_runs (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    ts                 TEXT NOT NULL,
    corpus             TEXT NOT NULL,
    stage              TEXT NOT NULL,
    side               TEXT NOT NULL,
    git_commit         TEXT NOT NULL DEFAULT '',
    workflow_id        TEXT NOT NULL DEFAULT '',
    run_id             TEXT NOT NULL DEFAULT '',
    unit_key           TEXT NOT NULL DEFAULT '',
    n_cpp_stems        INTEGER NOT NULL DEFAULT 0,
    n_total_stems      INTEGER NOT NULL DEFAULT 0,
    passed             INTEGER NOT NULL DEFAULT 0,
    failed             INTEGER NOT NULL DEFAULT 0,
    total              INTEGER NOT NULL DEFAULT 0,
    ok                 INTEGER NOT NULL DEFAULT 0,
    cpu_seconds        REAL,
    wall_seconds       REAL,
    case_sum_seconds   REAL,
    origin_cpu_seconds REAL,
    ratio              REAL,
    cases_json         TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_bench_runs_corpus_id
    ON bench_runs (corpus, id DESC);

CREATE INDEX IF NOT EXISTS idx_bench_runs_commit
    ON bench_runs (git_commit, corpus);

CREATE TABLE IF NOT EXISTS alerts (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    dedupe_key     TEXT NOT NULL,
    severity       TEXT NOT NULL,
    kind           TEXT NOT NULL,
    corpus         TEXT NOT NULL DEFAULT '',
    workflow_id    TEXT NOT NULL DEFAULT '',
    run_id         TEXT NOT NULL DEFAULT '',
    unit_key       TEXT NOT NULL DEFAULT '',
    status         TEXT NOT NULL DEFAULT 'open',
    summary        TEXT NOT NULL DEFAULT '',
    evidence_json  TEXT NOT NULL DEFAULT '{}',
    occurrences    INTEGER NOT NULL DEFAULT 1,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    acked_at       TEXT NOT NULL DEFAULT '',
    resolved_at    TEXT NOT NULL DEFAULT '',
    resolution     TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_alerts_status
    ON alerts (status, id DESC);

CREATE INDEX IF NOT EXISTS idx_alerts_dedupe_active
    ON alerts (dedupe_key, status);
