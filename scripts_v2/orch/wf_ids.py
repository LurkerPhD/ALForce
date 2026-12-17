"""Human-readable bilingual (Chinese / English) Temporal workflow IDs.

Kept strictly pure-Python (stdlib ``re`` only — no I/O, no ``os``, no ``time``,
no sqlite3, no subprocess) so Temporal workflows can import it directly inside
the deterministic workflow sandbox.
"""

from __future__ import annotations

import re

_FORTRAN_SUFFIX_RE = re.compile(r'\.(?:f90|f95|f03|f08|f77|for|f)$', re.IGNORECASE)
_UNSAFE_CHARS_RE = re.compile(r'[\s/\\()\[\]{}<>:;"\'`]+')
_CJK_RE = re.compile(r'[\u4e00-\u9fff]')
_ANCHOR_RE = re.compile(r'(?:\d{4}_)?(\d{6})$')

_ACTION_ZH = {
    'resume': '续跑',
    'reset': '重跑',
    'retry': '重试',
    'allcpp': '全C++验证',
}

_PHASE_ZH = {
    'f2c': '转换失败',
    'convert': '转换失败',
    'sweep': '编译失败',
    'build': '编译失败',
    'baseline': '基线失败',
    'stem': '运行失败',
    'runtime': '运行失败',
    'bisect': '二分定位',
}

_PHASE_EN = {
    'f2c': 'convert',
    'convert': 'convert',
    'sweep': 'build',
    'build': 'build',
    'baseline': 'baseline',
    'stem': 'runtime',
    'runtime': 'runtime',
    'bisect': 'bisect',
}


def normalize_lang(lang: str | None) -> str:
    """Return ``'zh'`` or ``'en'`` (defaults to ``'zh'``)."""
    if lang and lang.strip().lower() == 'en':
        return 'en'
    return 'zh'


def infer_lang(parent_wf_id: str) -> str:
    """Infer language from *parent_wf_id* so child workflows inherit it."""
    if parent_wf_id and _CJK_RE.search(parent_wf_id):
        return 'zh'
    if parent_wf_id:
        return 'en'
    return 'zh'


def _sanitize(text: str) -> str:
    cleaned = _UNSAFE_CHARS_RE.sub('_', (text or '').strip())
    return cleaned.strip('_-')


def normalize_corpus_name(raw: str) -> str:
    """Extract a clean corpus name from a config path, dir name, or slug."""
    val = (raw or '').strip()
    if not val:
        return ''
    # Take basename without relying on pathlib/os
    base = val.replace('\\', '/').rstrip('/').rsplit('/', 1)[-1]
    if base.lower().endswith('.json'):
        base = base[:-5]
    for prefix in ('f2c_', 'build_'):
        if base.startswith(prefix) and len(base) > len(prefix):
            base = base[len(prefix):]
            break
    return _sanitize(base)


def _clean_stem(stem_or_key: str) -> str:
    base = (stem_or_key or '').replace('\\', '/').rstrip('/').rsplit('/', 1)[-1]
    base = _FORTRAN_SUFFIX_RE.sub('', base)
    return _sanitize(base) or 'stem'


def extract_time_anchor(parent_wf_id: str) -> str:
    """Extract a short trailing time anchor (e.g. ``153512``) from *parent_wf_id*."""
    s = (parent_wf_id or '').strip()
    if not s:
        return '000000'
    m = _ANCHOR_RE.search(s)
    if m:
        return m.group(1)
    tail = s.rsplit('-', 1)[-1]
    return _sanitize(tail) or '000000'


def _join_parts(parts: list[str]) -> str:
    return '-'.join(p for p in parts if p)


def top_workflow_id(
    wf_name: str,
    *,
    corpus: str = '',
    action: str = '',
    fix: bool = False,
    entry_id: str = '',
    stem: str = '',
    phase: str = '',
    ts: str = '',
    lang: str = 'zh',
) -> str:
    """Build a human-readable top-level Temporal workflow ID."""
    lng = normalize_lang(lang)
    corp = normalize_corpus_name(corpus)
    act = (action or 'resume').strip().lower()
    stamp = _sanitize(ts)

    if wf_name == 'EddWorkflow':
        if lng == 'zh':
            if act == 'allcpp':
                head = 'EDD验证并修复' if fix else 'EDD验证'
                return _join_parts([head, corp, '全C++', stamp])
            head = 'EDD主流程' if fix else 'EDD推进'
            act_zh = _ACTION_ZH.get(act, _sanitize(act))
            return _join_parts([head, corp, act_zh, stamp])
        if act == 'allcpp':
            head = 'EDD-verify-fix' if fix else 'EDD-verify'
            return _join_parts([head, corp, 'allcpp', stamp])
        head = 'EDD' if fix else 'EDD-advance'
        return _join_parts([head, corp, _sanitize(act), stamp])

    if wf_name == 'BisectWorkflow':
        if lng == 'zh':
            head = 'EDD二分修复' if fix else 'EDD二分'
        else:
            head = 'EDD-bisect-fix' if fix else 'EDD-bisect'
        return _join_parts([head, corp, stamp])

    if wf_name == 'TddWorkflow':
        eid = _sanitize(entry_id)
        if lng == 'zh':
            return _join_parts(['TDD单测', eid, stamp]) if eid else _join_parts(['TDD主流程-清空待修队列', stamp])
        return _join_parts(['TDD-fix', eid, stamp]) if eid else _join_parts(['TDD-drain-queue', stamp])

    if wf_name == 'FixWorkflow':
        st = _clean_stem(stem) if stem else ''
        if lng == 'zh':
            ph = _PHASE_ZH.get(phase, _sanitize(phase))
            return _join_parts(['EDD↳提取', corp, ph, st, stamp])
        ph = _PHASE_EN.get(phase, _sanitize(phase))
        return _join_parts(['EDD-Fix', corp, ph, st, stamp])

    return _join_parts([_sanitize(wf_name), corp, stamp])


def child_fix_workflow_id(
    parent_wf_id: str,
    *,
    corpus: str,
    phase: str,
    stem_or_key: str,
    fix_round: int,
    continue_count: int = 0,
    lang: str | None = None,
) -> str:
    """Build a concise child ``FixWorkflow`` ID anchored to its parent."""
    lng = normalize_lang(lang) if lang is not None else infer_lang(parent_wf_id)
    corp = normalize_corpus_name(corpus)
    st = _clean_stem(stem_or_key)
    anchor = extract_time_anchor(parent_wf_id)

    if lng == 'zh':
        ph = _PHASE_ZH.get(phase, _sanitize(phase))
        rnd = f'第{fix_round}轮'
        return _join_parts(['EDD↳提取', corp, ph, st, rnd, anchor])

    ph = _PHASE_EN.get(phase, _sanitize(phase))
    rnd = f'try{fix_round}'
    return _join_parts(['EDD-Fix', corp, ph, st, rnd, anchor])


def child_tdd_workflow_id(
    parent_wf_id: str,
    *,
    corpus: str,
    entry_id: str,
    fix_round: int = 1,
    lang: str | None = None,
) -> str:
    """Build a concise grandchild ``TddWorkflow`` ID anchored to its parent."""
    lng = normalize_lang(lang) if lang is not None else infer_lang(parent_wf_id)
    corp = normalize_corpus_name(corpus)
    eid = _sanitize(entry_id)
    anchor = extract_time_anchor(parent_wf_id)

    if lng == 'zh':
        return _join_parts(['EDD↳提取↳TDD', corp, eid, f'第{fix_round}轮', anchor])
    return _join_parts(['EDD-Fix-TDD', corp, eid, f'try{fix_round}', anchor])


def child_bisect_workflow_id(
    parent_wf_id: str,
    *,
    corpus: str,
    fix: bool = False,
    lang: str | None = None,
) -> str:
    """Build a concise child ``BisectWorkflow`` ID anchored to its parent ``EddWorkflow``."""
    del fix  # anchor + corpus already identify the embedded bisect child
    lng = normalize_lang(lang) if lang is not None else infer_lang(parent_wf_id)
    corp = normalize_corpus_name(corpus)
    anchor = extract_time_anchor(parent_wf_id)
    if lng == 'zh':
        return _join_parts(['EDD↳二分', corp, anchor])
    return _join_parts(['EDD-Bisect', corp, anchor])
