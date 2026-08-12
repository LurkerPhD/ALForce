"""Tests for bisect_seed.py — seed bisect_ckpt.json from f2c_state.json.

The seeded checkpoint must be consumable by find_bad_apples.py --resume.
The mapping is lossless: PASS→clean, TODO/WIP→suspect, failures→bad.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SEED_SCRIPT = (PROJECT_ROOT / '.github' / 'skills' / 'bisect-seed'
               / 'scripts' / 'bisect_seed.py')


def _run(args, cwd=None):
    return subprocess.run([sys.executable, str(SEED_SCRIPT)] + args,
                          capture_output=True, text=True, cwd=cwd or PROJECT_ROOT)


def _state(tmp_path, stem_status):
    p = tmp_path / 'f2c_state.json'
    p.write_text(json.dumps({'stem_status': stem_status, 'updated': 'x'}))
    return p


def test_seed_full_mapping(tmp_path):
    state = _state(tmp_path, {'a.f': 'PASS', 'b.f': 'TODO', 'c.f': 'DIFF',
                              'd.f': 'PASS', 'e.f': 'BUILD_FAIL'})
    ckpt = tmp_path / 'bisect_ckpt.json'
    r = _run(['--state', str(state), '--ckpt', str(ckpt)])
    assert r.returncode == 0, r.stderr
    data = json.loads(ckpt.read_text())
    assert data['clean'] == ['a.f', 'd.f']
    assert data['suspect'] == ['b.f']
    assert data['bad'] == ['c.f', 'e.f']
    assert data['pending'] == []
    assert data['log_seq'] == 0
    assert data['cur_converted'] == []
    assert 'updated' in data


def test_seed_wip_and_todo_to_suspect(tmp_path):
    state = _state(tmp_path, {'a.f': 'PASS', 'b.f': 'TODO', 'c.f': 'WIP'})
    ckpt = tmp_path / 'bisect_ckpt.json'
    r = _run(['--state', str(state), '--ckpt', str(ckpt)])
    assert r.returncode == 0, r.stderr
    data = json.loads(ckpt.read_text())
    assert data['clean'] == ['a.f']
    assert data['suspect'] == ['b.f', 'c.f']
    assert data['bad'] == []


def test_seed_all_failure_states_to_bad(tmp_path):
    state = _state(tmp_path, {
        'a.f': 'BUILD_FAIL', 'b.f': 'DIFF', 'c.f': 'TIMEOUT',
        'd.f': 'SLOW', 'e.f': 'CRASHED', 'f.f': 'F2C_FAIL'})
    ckpt = tmp_path / 'bisect_ckpt.json'
    r = _run(['--state', str(state), '--ckpt', str(ckpt)])
    assert r.returncode == 0, r.stderr
    data = json.loads(ckpt.read_text())
    assert data['clean'] == []
    assert data['suspect'] == []
    assert data['bad'] == ['a.f', 'b.f', 'c.f', 'd.f', 'e.f', 'f.f']


def test_seed_no_stems_aborts(tmp_path):
    state = _state(tmp_path, {})
    ckpt = tmp_path / 'bisect_ckpt.json'
    r = _run(['--state', str(state), '--ckpt', str(ckpt)])
    assert r.returncode != 0
    assert not ckpt.exists()


def test_seed_missing_state_aborts(tmp_path):
    ckpt = tmp_path / 'bisect_ckpt.json'
    r = _run(['--state', str(tmp_path / 'nope.json'), '--ckpt', str(ckpt)])
    assert r.returncode != 0
    assert not ckpt.exists()


def test_seed_never_touches_state(tmp_path):
    state = _state(tmp_path, {'a.f': 'PASS', 'b.f': 'TODO', 'c.f': 'DIFF'})
    before = state.read_text()
    ckpt = tmp_path / 'bisect_ckpt.json'
    r = _run(['--state', str(state), '--ckpt', str(ckpt)])
    assert r.returncode == 0
    assert state.read_text() == before
