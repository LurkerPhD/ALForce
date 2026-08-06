"""Tests for config loading and bench helpers (edd/config.py, edd/bench.py)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import bench  # noqa: E402
from edd import config as cfg  # noqa: E402


# ── load_config ───────────────────────────────────────────────
def test_load_config_missing_file():
    with pytest.raises(SystemExit):
        cfg.load_config(Path('/nonexistent/config.json'))


def test_load_config_minimal(tmp_path):
    p = tmp_path / 'c.json'
    p.write_text('{"target_dir": "/tmp/x", "build_script": "b.py"}')
    c = cfg.load_config(p)
    assert c['target_dir'] == Path('/tmp/x')
    assert c['build_script'] == 'b.py'   # kept as str (resolved later)
    assert c['_config_dir'] == tmp_path.resolve()
    # defaults filled
    assert c.get('source_dirs') == []
    assert c.get('_config_dir') == tmp_path.resolve()


def test_load_config_bad_json(tmp_path):
    p = tmp_path / 'c.json'
    p.write_text('{not json')
    with pytest.raises(SystemExit):
        cfg.load_config(p)


def test_resolve_script_abs_and_rel(tmp_path):
    c = {'_config_dir': tmp_path}
    assert cfg.resolve_script('/abs/path.py', c) == Path('/abs/path.py')
    assert cfg.resolve_script('sub/x.py', c) == tmp_path / 'sub' / 'x.py'
    # fallback to PROJECT_ROOT when _config_dir is absent
    assert cfg.resolve_script('x.py', {}) == cfg.PROJECT_ROOT / 'x.py'


def test_benchmark_script_required():
    with pytest.raises(SystemExit):
        cfg.benchmark_script_path({})


def test_benchmark_script_override(tmp_path):
    c = {'_config_dir': tmp_path, 'benchmark_script': 'my_bench.py'}
    assert cfg.benchmark_script_path(c) == tmp_path / 'my_bench.py'


def test_tuning_defaults():
    t = cfg.Tuning()
    assert t.max_fix_attempts == 2
    assert t.max_verify_retries == 3
    assert 'BUILD_FAIL' in t.fix_trigger_states
    assert 'PASS' not in t.retry_reset_states


def test_tuning_load_overrides(monkeypatch, tmp_path):
    from edd import config as cfg_mod
    p = tmp_path / 'config.json'
    p.write_text('{"edd": {"max_fix_attempts": 5, "retry_reset_states": ["WIP"]}}')
    monkeypatch.setattr(cfg_mod, 'PROJECT_ROOT', tmp_path)
    t = cfg_mod.Tuning.load()
    assert t.max_fix_attempts == 5
    assert t.retry_reset_states == ('WIP',)
    assert t.max_verify_retries == 3  # untouched default


def test_tuning_load_missing_config(monkeypatch, tmp_path):
    from edd import config as cfg_mod
    monkeypatch.setattr(cfg_mod, 'PROJECT_ROOT', tmp_path)
    assert cfg_mod.Tuning.load().max_fix_attempts == 2  # defaults


# ── bench helpers ─────────────────────────────────────────────
def test_extract_fail_details_bench_failures():
    out = """PASS: 130
        FAIL D11-01-1B 10 diffs
        TIMEOUT T03-13-1A 10.0s"""
    d = bench.extract_fail_details(out, bench_ok=False)
    assert 'FAIL' in d and 'T03-13-1A' in d


def test_extract_fail_details_bench_ok_but_fail_line():
    out = 'FAIL D11-01-1B 10 diffs'
    d = bench.extract_fail_details(out, bench_ok=True)
    assert '10 diffs' in d


def test_extract_fail_details_ok_empty():
    assert bench.extract_fail_details('PASS: 131', True) == ''


def test_origin_ready():
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        p = Path(d)
        assert not bench.origin_ready(p)
        sub = p / 'D11-01-1A'
        sub.mkdir(parents=True)
        (sub / 'D11-01-1A.out').write_text('{}')
        assert bench.origin_ready(p)


def test_save_origin(tmp_path):
    results = tmp_path / 'results'
    (results / 'D11-01-1A').mkdir(parents=True)
    (results / 'D11-01-1A' / 'D11-01-1A.out').write_text('{}')
    (results / 'D11-01-1A' / 'golden.out').write_text('{}')  # skipped
    origin = tmp_path / 'origin'
    n = bench.save_origin(results, origin)
    assert n == 1
    assert (origin / 'D11-01-1A' / 'D11-01-1A.out').exists()
    assert not (origin / 'D11-01-1A' / 'golden.out').exists()
