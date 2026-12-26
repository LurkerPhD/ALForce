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

-- Paired Fortran/C++ corpus performance profiles (scripts_v2/corpus_perf.py).
-- One row per profile run, valid or not: an invalid run keeps its reason and
-- NULL ratios, so the archive records that a measurement was attempted and why
-- it could not be trusted.  ``profile_tier`` is 'simple' (clean timing + OS
-- resources) or 'detailed' (adds hardware counters and sampled hotspots).
CREATE TABLE IF NOT EXISTS perf_profiles (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    ts                   TEXT NOT NULL,
    corpus               TEXT NOT NULL,
    mode                 TEXT NOT NULL DEFAULT '',
    profile_tier         TEXT NOT NULL,
    git_commit           TEXT NOT NULL DEFAULT '',
    git_branch           TEXT NOT NULL DEFAULT '',
    git_dirty            INTEGER NOT NULL DEFAULT 0,
    valid                INTEGER NOT NULL DEFAULT 0,
    invalid_reason       TEXT NOT NULL DEFAULT '',
    parity_ok            INTEGER NOT NULL DEFAULT 0,
    fflags               TEXT NOT NULL DEFAULT '',
    cxxflags             TEXT NOT NULL DEFAULT '',
    flags_hash           TEXT NOT NULL DEFAULT '',
    omp_threads          INTEGER,
    cpu_pin              TEXT NOT NULL DEFAULT '',
    warmup               INTEGER,
    pairs                INTEGER,
    n_cases              INTEGER,
    n_effective_cases    INTEGER,
    n_short_cases        INTEGER,
    fort_cpu_median_s    REAL,
    cpp_cpu_median_s     REAL,
    cpu_ratio            REAL,
    fort_wall_median_s   REAL,
    cpp_wall_median_s    REAL,
    wall_ratio           REAL,
    fort_user_median_s   REAL,
    cpp_user_median_s    REAL,
    fort_sys_median_s    REAL,
    cpp_sys_median_s     REAL,
    fort_cpu_util        REAL,
    cpp_cpu_util         REAL,
    non_overlapping      INTEGER,
    within_noise         INTEGER,
    geomean_ratio        REAL,
    p50_ratio            REAL,
    p90_ratio            REAL,
    max_ratio            REAL,
    fort_peak_rss_kb     INTEGER,
    cpp_peak_rss_kb      INTEGER,
    peak_rss_ratio       REAL,
    fort_minflt          INTEGER,
    cpp_minflt           INTEGER,
    fort_majflt          INTEGER,
    cpp_majflt           INTEGER,
    fort_nvcsw           INTEGER,
    cpp_nvcsw            INTEGER,
    fort_nivcsw          INTEGER,
    cpp_nivcsw           INTEGER,
    fort_binary_bytes    INTEGER,
    cpp_binary_bytes     INTEGER,
    binary_size_ratio    REAL,
    fort_binary_sha256   TEXT NOT NULL DEFAULT '',
    cpp_binary_sha256    TEXT NOT NULL DEFAULT '',
    fort_loc             INTEGER,
    cpp_loc              INTEGER,
    convert_ok           INTEGER,
    convert_files_total  INTEGER,
    convert_files_ok     INTEGER,
    convert_files_err    INTEGER,
    convert_wall_s       REAL,
    convert_user_s       REAL,
    convert_sys_s        REAL,
    convert_sys_pct      REAL,
    convert_cpu_util     REAL,
    convert_effective_cores REAL,
    convert_parallel_efficiency REAL,
    convert_peak_procs   INTEGER,
    convert_avg_procs    REAL,
    convert_peak_rss_kb  INTEGER,
    convert_peak_tree_pss_kb INTEGER,
    convert_avg_tree_pss_kb  INTEGER,
    convert_peak_tree_rss_kb INTEGER,
    convert_pss_per_kloc_kb  REAL,
    convert_minflt       INTEGER,
    convert_majflt       INTEGER,
    convert_nvcsw        INTEGER,
    convert_nivcsw       INTEGER,
    convert_loc_per_sec  REAL,
    loc_expansion_ratio  REAL,
    convert_hir_entities INTEGER,
    convert_hir_nodes    INTEGER,
    convert_hir_storage  INTEGER,
    instructions_ratio   REAL,
    cycles_ratio         REAL,
    ipc_fortran          REAL,
    ipc_cpp              REAL,
    branch_miss_ratio    REAL,
    cache_miss_ratio     REAL,
    l1d_miss_ratio       REAL,
    dtlb_miss_ratio      REAL,
    frontend_stall_ratio REAL,
    artifact_dir         TEXT NOT NULL DEFAULT '',
    env_json             TEXT NOT NULL DEFAULT '{}',
    hygiene_warnings_json TEXT NOT NULL DEFAULT '[]',
    cases_json           TEXT NOT NULL DEFAULT '[]',
    top_slow_json        TEXT NOT NULL DEFAULT '[]',
    perf_stat_json       TEXT NOT NULL DEFAULT '{}',
    hotspots_json        TEXT NOT NULL DEFAULT '{}',
    convert_json         TEXT NOT NULL DEFAULT '{}',
    runs_raw_json        TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_perf_profiles_corpus_id
    ON perf_profiles (corpus, id DESC);

CREATE INDEX IF NOT EXISTS idx_perf_profiles_commit
    ON perf_profiles (git_commit, corpus);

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

-- Parallel engineering issue tracker (separate from the TDD ``todo`` gate).
-- Tracks scanned memory/RSS anomalies, runtime/conversion performance hotspots,
-- harness/protocol defects, and compiler/runtime issues without blocking or
-- being auto-drained by ``EddWorkflow``/``TddWorkflow``.
CREATE TABLE IF NOT EXISTS issues (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    dedupe_key    TEXT NOT NULL DEFAULT '',
    title         TEXT NOT NULL,
    category      TEXT NOT NULL,
    severity      TEXT NOT NULL DEFAULT 'medium',
    status        TEXT NOT NULL DEFAULT 'open',
    corpus        TEXT NOT NULL DEFAULT '',
    metric        TEXT NOT NULL DEFAULT '',
    evidence_json TEXT NOT NULL DEFAULT '{}',
    repro_case    TEXT NOT NULL DEFAULT '',
    fix_commit    TEXT NOT NULL DEFAULT '',
    resolution    TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    closed_at     TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_issues_status
    ON issues (status, id DESC);

CREATE INDEX IF NOT EXISTS idx_issues_category
    ON issues (category, status, id DESC);

CREATE INDEX IF NOT EXISTS idx_issues_dedupe_active
    ON issues (dedupe_key, status);
