"""Unit tests for the scripts_v2 todo_v2 module (format/round-trip/mutations).

Run:  python3 -m pytest scripts_v2/tests/ -q
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import todo_v2  # noqa: E402


@pytest.fixture
def todo_path(tmp_path):
    return tmp_path / 'todo_v2.md'


def _sample_entries():
    return todo_v2.generate(
        failures={
            'gap_aaa': {'configs': ['i8_gfortran'], 'fail_type': 'BUILD_FAIL'},
            'gap_bbb': {'configs': ['i4_gfortran', 'i4_ifort'], 'fail_type': 'DIFF'},
        },
        unit_failures=['test_gap_ccc'])


def test_generate_and_roundtrip(todo_path):
    todo_v2.write(todo_path, _sample_entries())
    parsed = todo_v2.parse(todo_path)
    assert [e.id for e in parsed] == ['gap_aaa', 'gap_bbb', 'test_gap_ccc']
    assert parsed[0].fail_type == 'BUILD_FAIL'
    assert parsed[0].configs == ['i8_gfortran']
    assert parsed[1].configs == ['i4_gfortran', 'i4_ifort']
    assert todo_v2.next_open(parsed).id == 'gap_aaa'


def test_mark_done_moves_entry(todo_path):
    todo_v2.write(todo_path, _sample_entries())
    todo_v2.mark_done(todo_path, 'gap_aaa')
    by_id = {e.id: e for e in todo_v2.parse(todo_path)}
    assert by_id['gap_aaa'].status == 'done'
    assert todo_v2.next_open(todo_path and todo_v2.parse(todo_path)).id == 'gap_bbb'


def test_bump_retries_and_skip(todo_path):
    todo_v2.write(todo_path, _sample_entries())
    todo_v2.bump_retries(todo_path, 'gap_bbb')
    assert {e.id: e.retries for e in todo_v2.parse(todo_path)}['gap_bbb'] == 1
    todo_v2.mark_done(todo_path, 'gap_aaa')
    todo_v2.mark_skip(todo_path, 'gap_bbb')
    assert todo_v2.next_open(todo_v2.parse(todo_path)).id == 'test_gap_ccc'


def test_prose_body_roundtrip(todo_path):
    todo_path.write_text("""### gap_x

```yaml
id: gap_x
status: open
kind: test_case
stem: x
test: gap_x
fail_type: DIFF
configs: [i4_gfortran]
created: "2026-08-06"
retries: 0
```

- [ ] 这是人工写的描述
- 多行正文
""", encoding='utf-8')
    p = todo_v2.parse(todo_path)
    assert p[0].body == '- [ ] 这是人工写的描述\n- 多行正文'
    todo_v2.write(todo_path, p)
    assert '- [ ] 这是人工写的描述' in todo_v2.parse(todo_path)[0].body


def test_mark_reopen(todo_path):
    todo_v2.write(todo_path, _sample_entries())
    todo_v2.mark_skip(todo_path, 'gap_bbb')
    todo_v2.mark_reopen(todo_path, 'gap_bbb')
    by_id = {e.id: e for e in todo_v2.parse(todo_path)}
    assert by_id['gap_bbb'].status == 'open'
    assert todo_v2.next_open(todo_v2.parse(todo_path)).id == 'gap_aaa'


def test_format_error_no_yaml_block(todo_path):
    todo_path.write_text('### x\n\nno yaml here\n', encoding='utf-8')
    with pytest.raises(todo_v2.TodoFormatError):
        todo_v2.parse(todo_path)


def test_format_error_unclosed_yaml(todo_path):
    todo_path.write_text("### x\n\n```yaml\nid: x\n", encoding='utf-8')
    with pytest.raises(todo_v2.TodoFormatError):
        todo_v2.parse(todo_path)


def test_format_error_missing_field(todo_path):
    todo_path.write_text("### x\n\n```yaml\nid: x\n```\n", encoding='utf-8')
    with pytest.raises(todo_v2.TodoFormatError):
        todo_v2.parse(todo_path)


def test_format_error_id_mismatch(todo_path):
    todo_path.write_text("### x\n\n```yaml\nid: y\nstatus: open\nkind: test_case\n```\n",
                         encoding='utf-8')
    with pytest.raises(todo_v2.TodoFormatError):
        todo_v2.parse(todo_path)


def test_requirement_entries_preserved():
    existing = [todo_v2.Entry(id='req1', kind='requirement', status='open',
                              body='manual item')]
    entries = todo_v2.generate({}, [], existing)
    assert [e.id for e in entries] == ['req1']


def test_done_entries_stay_done():
    existing = [todo_v2.Entry(id='gap_aaa', status='done', kind='test_case')]
    entries = todo_v2.generate({'gap_aaa': {'configs': ['i8_gfortran'],
                                            'fail_type': 'DIFF'}}, [], existing)
    assert entries[0].status == 'done'
    assert entries[0].fail_type == 'DIFF'
