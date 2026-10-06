#!/usr/bin/env python3
"""
MYSTRAN 纯 Fortran vs 混合版 (f2c_state) 时间对比基准
=====================================================
用同一套 MYSTRAN 验证 deck 分别跑纯 Fortran 参考二进制和混合
(Fortran/C++) 二进制,产出逐 deck 与整体的耗时对比,用于回答:

  * 混合版整体比纯 Fortran 慢多少? (parity 判定)
  * 哪些 deck 是热点? 哪些 deck 的混合/纯比值劣化最严重? (找问题)

测量方法
--------
两阶段:

  * Phase A (全量单跑): 两个二进制各跑一遍全部 deck,记录 wall 与
    MYSTRAN 自报 "Total CPU time",同时判定 CRASHED / TIMEOUT。
  * Phase B (慢 deck 交错重复): 对 Phase A 中参考端 wall >= --min-time
    的 deck,交替运行两个二进制共 --repeat 轮 (ABAB...),每轮翻转先后
    顺序以抹平时钟漂移,取各自中位数作为该 deck 的稳定耗时。

被任一二进制 CRASHED / TIMEOUT 的 deck 不参与求和与比值统计,但会单独
报告 (排除不是隐藏)。parity 判定:

  * total_ratio = mixed_total / fort_total (仅统计两端都 OK 的 deck)
  * PASS 当 total_ratio <= --target-ratio 且所有 deck 比值 <= --max-deck-ratio

结果写入 <build_dir>/timebench/<ts>/(report.md | report.json | times.csv)。

临时文件约束: 工作目录建在 <build_dir>/timebench/ 下 (build_* 被 gitignore
覆盖),不污染项目树。
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import shutil
import subprocess
import sys
import time
from shutil import which
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

# 语料的 deck 清单位于它自己的验收计划里 (verification_plan.json)。
# 旧写法 import benchmark_mystran 的 read_deck_files/CASES_FILE/DECKS_ROOT ——
# 那正是让那个脚本无法删除的原因:清单只存在于它的 Python 里。
from alcorpora.verify import suite as bench_suite  # noqa: E402
from alcorpora.verification_plan import VerificationPlan  # noqa: E402
DEFAULT_BUILD_DIR = PROJECT_ROOT / "build_mystran"
STATE_FILE = DEFAULT_BUILD_DIR / "f2c_state.json"
DEFAULT_MIXED = DEFAULT_BUILD_DIR / "curr" / "bin" / "mystran"
DEFAULT_REF = DEFAULT_BUILD_DIR / "origin_release" / "bin" / "mystran"
# The build entry point is the GENERIC one: a corpus is described by its
# private protocol and built through the same path as every other corpus
# (src/flat_cmake.py).  The per-corpus builder this used to name is gone.
BUILD_SCRIPT = PROJECT_ROOT / "scripts_v2" / "edd" / "generic_builder.py"
MYSTRAN_CONFIG = PROJECT_ROOT / "f2c_mystran.json"

_C = {
    "green": "\033[32m", "red": "\033[31m",
    "yellow": "\033[33m", "cyan": "\033[36m", "bold": "\033[1m",
    "reset": "\033[0m",
}

_CPU_RE = re.compile(r"Total CPU time\s*=\s*([\d.Ee+-]+)\s*seconds")


def _load_state() -> dict | None:
    if not STATE_FILE.exists():
        return None
    try:
        return json.loads(STATE_FILE.read_text())
    except (json.JSONDecodeError, OSError):
        return None


def _state_summary(state: dict | None) -> str:
    if not state:
        return "(no f2c_state.json)"
    ss = state.get("stem_status", {})
    from collections import Counter
    c = Counter(ss.values())
    return f"{c.get('PASS', 0)} PASS / {c.get('TODO', 0)} TODO / {c.get('WIP', 0)} WIP" \
           f" (updated {state.get('updated', '?')})"


def _extract_cpu(f06_bytes: bytes) -> float | None:
    """从 .F06 提取 MYSTRAN 自报 'Total CPU time = X seconds'."""
    text = f06_bytes.decode("utf-8", errors="replace")
    m = _CPU_RE.search(text)
    if not m:
        return None
    try:
        return float(m.group(1))
    except ValueError:
        return None


def _safe_rel(deck_rel: str) -> Path:
    """把 deck 相对路径映射成安全的工作子目录名."""
    return Path(deck_rel.replace("\\", "/"))


def _plan():
    return VerificationPlan.load(DEFAULT_BUILD_DIR / 'verification_plan.json')


def _plan_env(plan):
    """The run-time roots the plan's discovery needs."""
    from alcorpora.verify import reference as bench
    build = DEFAULT_BUILD_DIR
    cfg = {'target_dir': str(build), 'tree_root': str(build),
           'protocol': str(build / 'protocol_fortran.json'),
           '_config_dir': build}
    return bench.plan_env(plan, build, cfg, origin_dir=build / 'origin_release')


def _plan_cases():
    """The corpus's cases, as the plan's own discovery resolves them.

    Not re-parsed here: the case list has an INCLUDE chain and a record
    layout, and the runner already implements both.  A second reader would be
    a second answer to "which decks does this corpus have", and the one that
    drifted would be the one nobody looked at.
    """
    plan = _plan()
    return bench_suite.discover(plan, _plan_env(plan))


def _plan_decks() -> list:
    """The decks to time: every case the plan discovers, deepest paths first."""
    return [str(c.deck_rel or c.input.name) for c in _plan_cases()]


def _decks_root() -> Path:
    """The directory the plan's deck paths are relative to."""
    spec = _plan().cases or {}
    return Path(spec.get('deck_root') or spec.get('root', ''))


def run_one(exe: Path, deck_rel: str, work_root: Path,
            timeout: int) -> dict:
    """跑一个 deck,返回 {ok, reason, wall, cpu, f06}."""
    deck_path = _decks_root() / deck_rel
    if not deck_path.exists():
        return {"ok": False, "reason": "MISSING", "wall": 0.0, "cpu": None,
                "f06": b""}

    work_dir = work_root / _safe_rel(deck_rel).with_suffix("")
    if work_dir.exists():
        shutil.rmtree(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(deck_path, work_dir / deck_path.name)

    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            [str(exe), deck_path.name],
            cwd=work_dir,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "reason": "TIMEOUT", "wall": time.monotonic() - t0,
                "cpu": None, "f06": b""}
    wall = time.monotonic() - t0

    if proc.returncode != 0:
        return {"ok": False, "reason": "CRASHED", "wall": wall, "cpu": None,
                "f06": b""}

    out_path = work_dir / (Path(deck_path.name).stem + ".F06")
    if not out_path.exists():
        return {"ok": False, "reason": "NOOUTPUT", "wall": wall, "cpu": None,
                "f06": b""}
    f06 = out_path.read_bytes()
    return {"ok": True, "reason": "OK", "wall": wall, "cpu": _extract_cpu(f06),
            "f06": f06}


def _median(xs: list[float]) -> float:
    xs = sorted(xs)
    n = len(xs)
    if n == 0:
        return 0.0
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2.0


def phase_a(mixed: Path, ref: Path, decks: list[str], work_root: Path,
            timeout: int, min_time: float, progress: bool = True
            ) -> tuple[dict, list[str]]:
    """全量单跑两个二进制. 返回 (per_deck, 需要进入 Phase B 的 deck 列表)."""
    per_deck: dict[str, dict] = {}
    for deck in decks:
        per_deck[deck] = {}
    slow: list[str] = []

    for deck in decks:
        if progress:
            print(f"  [A] {deck}", file=sys.stderr)
        r_mixed = run_one(mixed, deck, work_root, timeout)
        r_ref = run_one(ref, deck, work_root, timeout)
        per_deck[deck]["mixed"] = r_mixed
        per_deck[deck]["ref"] = r_ref
        # 参考端 OK 且够慢 → Phase B
        if r_ref["ok"] and r_ref["wall"] >= min_time:
            slow.append(deck)
    return per_deck, slow


def phase_b(mixed: Path, ref: Path, decks: list[str], work_root: Path,
            timeout: int, repeat: int, progress: bool = True
            ) -> dict:
    """对慢 deck 交错重复计时. 返回 deck -> {mixed: [t..], ref: [t..]}."""
    acc: dict[str, dict] = {d: {"mixed": [], "ref": []} for d in decks}
    for d in decks:
        for rnd in range(repeat):
            if progress:
                print(f"  [B] {d} round {rnd + 1}/{repeat}", file=sys.stderr)
            # 每轮翻转先后顺序抹平时钟漂移
            order = [(ref, "ref"), (mixed, "mixed")] if rnd % 2 == 0 \
                else [(mixed, "mixed"), (ref, "ref")]
            for exe, key in order:
                res = run_one(exe, d, work_root, timeout)
                if res["ok"]:
                    acc[d][key].append(res["wall"])
                else:
                    acc[d][key].append(float("nan"))
    return acc


def _fmt(x: float) -> str:
    return f"{x:.4f}"


def build_report(per_deck: dict, b_acc: dict, decks: list[str],
                 args) -> dict:
    """汇总成结构化报告."""
    rows: list[dict] = []
    measured = set(b_acc.keys())

    # 逐 deck: 取 Phase B 中位数;无 Phase B 时用 Phase A 单跑
    for deck in decks:
        d = per_deck[deck]
        row = {"deck": deck}
        for key, label in (("mixed", "mixed"), ("ref", "ref")):
            r = d[key]
            row[f"{key}_ok"] = bool(r["ok"])
            row[f"{key}_reason"] = r["reason"]
            if r["ok"]:
                row[f"{key}_wall"] = r["wall"]
                row[f"{key}_cpu"] = r["cpu"]
            else:
                row[f"{key}_wall"] = None
                row[f"{key}_cpu"] = None
        if deck in measured:
            m_times = [t for t in b_acc[deck]["mixed"] if not _isnan(t)]
            r_times = [t for t in b_acc[deck]["ref"] if not _isnan(t)]
            if m_times:
                row["mixed_wall"] = _median(m_times)
                row["mixed_rep"] = len(m_times)
            if r_times:
                row["ref_wall"] = _median(r_times)
                row["ref_rep"] = len(r_times)
        rows.append(row)

    # 统计用子集: 两端都 OK 且 wall 非 None
    valid = [r for r in rows
             if r["mixed_ok"] and r["ref_ok"]
             and r["mixed_wall"] is not None and r["ref_wall"] is not None]

    fort_total = sum(r["ref_wall"] for r in valid)
    mixed_total = sum(r["mixed_wall"] for r in valid)
    ratio = mixed_total / fort_total if fort_total > 0 else float("inf")

    # CPU 自报总值 (仅取两端都有 cpu 的 deck,更公平)
    cvalid = [r for r in valid if r["mixed_cpu"] is not None
              and r["ref_cpu"] is not None]
    ref_cpu = sum(r["ref_cpu"] for r in cvalid)
    mixed_cpu = sum(r["mixed_cpu"] for r in cvalid)
    cpu_ratio = mixed_cpu / ref_cpu if ref_cpu > 0 else float("inf")

    # 逐 deck 比值
    for r in valid:
        r["ratio"] = r["mixed_wall"] / r["ref_wall"] if r["ref_wall"] else None

    # 排序: 热点 (混合 wall 降序) 与劣化 (ratio 降序)
    hot = sorted(valid, key=lambda r: r["mixed_wall"] or 0, reverse=True)
    worst = sorted([r for r in valid if r.get("ratio") is not None],
                   key=lambda r: r["ratio"] or 0, reverse=True)

    # 排除集合
    excluded = [r for r in rows
                if not r["mixed_ok"] or not r["ref_ok"]
                or r["mixed_wall"] is None or r["ref_wall"] is None]

    pass_ok = ratio <= args.target_ratio
    deck_ok = all((r.get("ratio") or 0) <= args.max_deck_ratio for r in valid)
    verdict = "PASS" if (pass_ok and deck_ok and len(valid) > 0) else "FAIL"

    report = {
        "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "state": _state_summary(_load_state()),
        "binaries": {
            "mixed": str(args.mixed_exe),
            "ref": str(args.ref_exe),
        },
        "params": {
            "repeat": args.repeat, "min_time": args.min_time,
            "timeout": args.timeout, "target_ratio": args.target_ratio,
            "max_deck_ratio": args.max_deck_ratio,
        },
        "totals": {
            "decks_total": len(rows),
            "decks_valid": len(valid),
            "decks_excluded": len(excluded),
            "fort_total_wall": round(fort_total, 4),
            "mixed_total_wall": round(mixed_total, 4),
            "total_ratio": round(ratio, 4),
            "fort_total_cpu": round(ref_cpu, 4),
            "mixed_total_cpu": round(mixed_cpu, 4),
            "cpu_ratio": round(cpu_ratio, 4),
        },
        "parity": {
            "verdict": verdict,
            "total_within_target": pass_ok,
            "all_decks_within_max": deck_ok,
            "target_ratio": args.target_ratio,
            "max_deck_ratio": args.max_deck_ratio,
        },
        "hot_top": [
            {"deck": r["deck"], "mixed_wall": r["mixed_wall"],
             "ref_wall": r["ref_wall"], "ratio": r.get("ratio")}
            for r in hot[: args.top]
        ],
        "worst_ratio_top": [
            {"deck": r["deck"], "ratio": r["ratio"],
             "mixed_wall": r["mixed_wall"], "ref_wall": r["ref_wall"]}
            for r in worst[: args.top]
        ],
        "excluded": [
            {"deck": r["deck"], "mixed": r["mixed_reason"],
             "ref": r["ref_reason"]} for r in excluded
        ],
        "per_deck": rows,
    }
    return report


def _isnan(x) -> bool:
    return isinstance(x, float) and x != x


# ═══════════════════════════════════════════════════════════════════
#  工具诊断 (strace / perf) — 系统性效率问题的证据采集
# ═══════════════════════════════════════════════════════════════════
# 对热点 deck 逐二进制采集 syscall 汇总 (strace -c) 与硬件计数器
# (perf stat)。工具缺失时输出 "missing" 标注,不阻塞报告。

_FLAMEGRAPH = Path.home() / ".local" / "bin" / "flamegraph.pl"
_STACKCOLLAPSE = Path.home() / ".local" / "bin" / "stackcollapse-perf.pl"
_TIME_V = Path("/usr/bin/time")


def _find_tools() -> dict:
    """探测诊断工具; time 是 shell 内建, 必须显式用 /usr/bin/time。"""
    return {
        "strace": which("strace"),
        "perf": which("perf"),
        "perf_record": which("perf"),
        "time_v": str(_TIME_V) if _TIME_V.exists() else None,
        "flamegraph": _FLAMEGRAPH if _FLAMEGRAPH.exists() else None,
        "stackcollapse": _STACKCOLLAPSE if _STACKCOLLAPSE.exists() else None,
        "valgrind": which("valgrind"),
        "ltrace": which("ltrace"),
    }


_TOOLS = _find_tools()


def _run_tool(cmd: list[str], cwd: Path, timeout: int
              ) -> tuple[int, str]:
    """跑一个诊断工具,返回 (returncode, combined_output)。"""
    try:
        p = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True,
                           timeout=timeout)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, "(timeout)"
    except OSError as exc:
        return 127, str(exc)


def profile_deck(exe: Path, deck_rel: str, work_root: Path,
                 timeout: int, extra: bool = False) -> dict:
    """对一个 deck+二进制组合做工具诊断。

    返回 {strace, perf, time_v, perf_record} 各项:
      * strace -c      → syscall 汇总 (计数/耗时)
      * perf stat      → 硬件计数器 (cycles/instructions/cache/branch)
      * /usr/bin/time -v → rusage 拆分 (user/sys/peak RSS/page faults)
      * perf record    → CPU 采样热点函数 TOP (call-graph dwarf)
    工具缺失时各项为 {"missing": reason},不阻塞报告。
    """
    out: dict = {"strace": None, "perf": None, "wall": None}
    deck_path = _decks_root() / deck_rel
    if not deck_path.exists():
        return out

    def _fresh_dir(tag: str) -> Path:
        d = work_root / f"profile_{tag}_{Path(exe).stem}"
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True, exist_ok=True)
        shutil.copy2(deck_path, d / deck_path.name)
        return d

    # ── strace -c: syscall 汇总 ─────────────────────────────
    if _TOOLS["strace"]:
        d = _fresh_dir("strace")
        rc, text = _run_tool(
            [str(_TOOLS["strace"]), "-c", "-f", str(exe), deck_path.name],
            d, timeout)
        if rc == 0:
            out["strace"] = {"raw": text.strip()}
        else:
            out["strace"] = {"error": f"exit {rc}", "raw": text.strip()[:2000]}
    else:
        out["strace"] = {"missing": "strace not installed"}

    # ── perf stat: 硬件计数器 ───────────────────────────────
    if _TOOLS["perf"]:
        d = _fresh_dir("perf")
        rc, text = _run_tool(
            [str(_TOOLS["perf"]), "stat", "-x;", "-e",
             "task-clock,cycles,instructions,branches,branch-misses,"
             "cache-references,cache-misses,context-switches,page-faults",
             str(exe), deck_path.name],
            d, timeout)
        if rc in (0, None):
            out["perf"] = {"raw": text.strip()}
        else:
            out["perf"] = {"error": f"exit {rc}", "raw": text.strip()[:2000]}
    else:
        out["perf"] = {"missing": "perf not installed"}

    # ── /usr/bin/time -v: rusage 拆分 (user/sys/peak RSS) ──
    if _TOOLS["time_v"]:
        d = _fresh_dir("timev")
        rc, text = _run_tool(
            [str(_TOOLS["time_v"]), "-v", str(exe), deck_path.name],
            d, timeout)
        if rc in (0, None):
            out["time_v"] = {"raw": text.strip()}
        else:
            # /usr/bin/time 的 exit code 继承被测程序; 解析输出而非看 rc
            out["time_v"] = {"raw": text.strip()}
    else:
        out["time_v"] = {"missing": "/usr/bin/time not installed"}

    # ── perf record: CPU 采样, 热点函数 TOP + 火焰图 ────────
    if _TOOLS["perf_record"]:
        d = _fresh_dir("perfrec")
        perf_data = d / "perf.data"
        rc, _ = _run_tool(
            [str(_TOOLS["perf_record"]), "record", "-o", str(perf_data),
             "-g", "--call-graph", "dwarf", "-F", "1999",
             "--", str(exe), deck_path.name],
            d, timeout)
        if perf_data.exists():
            rc2, text = _run_tool(
                [str(_TOOLS["perf_record"]), "report", "-i", str(perf_data),
                 "--stdio", "--no-children", "-n"],
                d, timeout)
            # 只保留热点函数行 (Overhead/Symbol 表)
            hot_funcs = _parse_perf_report(text)
            entry: dict = {"hot_functions": hot_funcs[:20],
                           "raw_head": text.strip()[:3000]}
            # 火焰图 (perf script → stackcollapse-perf.pl → flamegraph.pl)
            if _TOOLS["flamegraph"] and _TOOLS["stackcollapse"]:
                import subprocess as _sp
                rc3, folded = _run_tool(
                    [str(_TOOLS["perf_record"]), "script", "-i",
                     str(perf_data)],
                    d, timeout)
                try:
                    p1 = _sp.run([str(_TOOLS["stackcollapse"])],
                                 input=folded, capture_output=True,
                                 text=True, timeout=timeout)
                    svg_name = f"flame_{Path(exe).stem}_{Path(deck_path).stem}.svg"
                    p2 = _sp.run([str(_TOOLS["flamegraph"]), "--title",
                                  f"{deck_rel} — {Path(exe).name}",
                                  "--countname", "samples"],
                                 input=p1.stdout, capture_output=True,
                                 text=True, timeout=timeout)
                    if p2.stdout:
                        (d.parent / svg_name).write_text(p2.stdout)
                        entry["flamegraph"] = svg_name
                except (OSError, _sp.TimeoutExpired):
                    pass
            out["perf_record"] = entry
            try:
                perf_data.unlink()
            except OSError:
                pass
        else:
            out["perf_record"] = {"error": f"perf record exit {rc}"}
    else:
        out["perf_record"] = {"missing": "perf not installed"}

    # ── ltrace: 库函数级追踪 (开销大, 仅 --extra 时) ────────
    if extra and _TOOLS["ltrace"]:
        d = _fresh_dir("ltrace")
        rc, text = _run_tool(
            [str(_TOOLS["ltrace"]), "-c", "-f", str(exe), deck_path.name],
            d, timeout * 3)
        if rc == 0:
            out["ltrace"] = {"raw": text.strip()[:8000]}
        else:
            out["ltrace"] = {"error": f"exit {rc}",
                             "raw": text.strip()[:2000]}
    elif extra:
        out["ltrace"] = {"missing": "ltrace not installed"}

    # ── callgrind: 精确指令计数 (慢 20-50x, 仅 --extra 时) ──
    if extra and _TOOLS["valgrind"]:
        import subprocess as _sp
        d = _fresh_dir("callgrind")
        cg_out = d / "callgrind.out"
        try:
            p = _sp.run(
                [str(_TOOLS["valgrind"]), "--tool=callgrind",
                 f"--callgrind-out-file={cg_out}", str(exe), deck_path.name],
                cwd=d, capture_output=True, text=True,
                timeout=timeout * 10)
            if cg_out.exists():
                ann = which("callgrind_annotate")
                if ann:
                    rc3, text = _run_tool([ann, str(cg_out)], d, timeout)
                    out["callgrind"] = {"raw": text.strip()[:8000]}
                else:
                    out["callgrind"] = {"out_file": str(cg_out)}
        except _sp.TimeoutExpired:
            out["callgrind"] = {"error": "timeout"}
    elif extra:
        out["callgrind"] = {"missing": "valgrind not installed"}

    return out


def _parse_perf_report(raw: str) -> list[dict]:
    """解析 perf report --stdio 的符号表 → [{overhead, symbol}]。

    数据行格式: ``58.25%  1  mystran  mystran  [.] symbol`` —
    符号取 ``[.]`` 之后的部分 (排除内核地址 [k] 行)。
    """
    rows: list[dict] = []
    for line in raw.splitlines():
        if line.strip().startswith("#") or not line.strip():
            continue
        m = re.match(r"\s*([\d.]+)%\s+(\d+)\s+\S+\s+\S+\s+\[\.?\]\s+(\S.*)", line)
        if m:
            rows.append({"overhead_pct": float(m.group(1)),
                         "samples": int(m.group(2)),
                         "symbol": m.group(3).strip()})
    rows.sort(key=lambda r: r["overhead_pct"], reverse=True)
    return rows


def _parse_strace_summary(raw: str) -> list[dict]:
    """解析 strace -c 的 syscall 汇总表 (calls/total列)。"""
    rows: list[dict] = []
    for line in raw.splitlines():
        m = re.match(
            r"\s*([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+(\d+)\s+(\d+)\s+(\S+)\s*$",
            line)
        if m:
            rows.append({
                "time_pct": float(m.group(1)),
                "seconds": float(m.group(2)),
                "usecs_call": float(m.group(3)),
                "calls": int(m.group(4)),
                "errors": int(m.group(5)),
                "syscall": m.group(6),
            })
    rows.sort(key=lambda r: r["calls"], reverse=True)
    return rows


def _parse_perf_stat(raw: str) -> dict:
    """解析 perf stat -x; 输出 (value;unit;name;...) 行。"""
    metrics: dict[str, str] = {}
    for line in raw.splitlines():
        parts = line.split(";")
        if len(parts) >= 3 and parts[0].strip():
            metrics[parts[2].strip()] = parts[0].strip()
    return metrics


def compare_profile(mixed_prof: dict, ref_prof: dict) -> dict:
    """对齐两个二进制的诊断数据,产出对比结构。"""
    cmp: dict = {}

    # strace 对比: syscall 计数差
    m_s = _parse_strace_summary(mixed_prof.get("strace", {}).get("raw", "")) \
        if isinstance(mixed_prof.get("strace"), dict) else []
    r_s = _parse_strace_summary(ref_prof.get("strace", {}).get("raw", "")) \
        if isinstance(ref_prof.get("strace"), dict) else []
    if m_s or r_s:
        r_by = {r["syscall"]: r for r in r_s}
        m_by = {r["syscall"]: r for r in m_s}
        all_sc = sorted(set(r_by) | set(m_by))
        sc_rows = []
        for sc in all_sc:
            mc = m_by[sc]["calls"] if sc in m_by else 0
            rc_ = r_by[sc]["calls"] if sc in r_by else 0
            sc_rows.append({"syscall": sc, "mixed": mc, "ref": rc_,
                            "delta": mc - rc_})
        sc_rows.sort(key=lambda r: abs(r["delta"]), reverse=True)
        cmp["syscall_delta_top"] = sc_rows[:15]
        cmp["syscall_totals"] = {
            "mixed": sum(r["calls"] for r in m_s),
            "ref": sum(r["calls"] for r in r_s),
        }

    # perf 对比: 关键指标
    m_p = _parse_perf_stat(mixed_prof.get("perf", {}).get("raw", "")
                           ) if isinstance(mixed_prof.get("perf"), dict) else {}
    r_p = _parse_perf_stat(ref_prof.get("perf", {}).get("raw", "")
                           ) if isinstance(ref_prof.get("perf"), dict) else {}
    if m_p or r_p:
        cmp["perf_metrics"] = {}
        for k in sorted(set(m_p) | set(r_p)):
            cmp["perf_metrics"][k] = {"mixed": m_p.get(k),
                                      "ref": r_p.get(k)}

    # /usr/bin/time -v 对比: user/sys/RSS
    def _parse_time_v(raw: str) -> dict:
        out = {}
        for line in raw.splitlines():
            for key, pat in (
                    ("user", r"User time \(seconds\):\s*([\d.]+)"),
                    ("sys", r"System time \(seconds\):\s*([\d.]+)"),
                    ("wall", r"Elapsed \(wall clock\) time[^:]*:\s*([\d:.]+)"),
                    ("max_rss", r"Maximum resident set size.*?:\s*(\d+)"),
                    ("page_faults", r"Minor \(reclaiming a frame\).*?:\s*(\d+)")):
                m = re.search(pat, line)
                if m:
                    out[key] = m.group(1).strip()
        return out

    m_t = _parse_time_v(mixed_prof.get("time_v", {}).get("raw", "")
                        ) if isinstance(mixed_prof.get("time_v"), dict) else {}
    r_t = _parse_time_v(ref_prof.get("time_v", {}).get("raw", "")
                        ) if isinstance(ref_prof.get("time_v"), dict) else {}
    if m_t or r_t:
        cmp["rusage"] = {}
        for k in ("user", "sys", "wall", "max_rss", "page_faults"):
            if k in m_t or k in r_t:
                cmp["rusage"][k] = {"mixed": m_t.get(k), "ref": r_t.get(k)}

    # perf record 热点函数 (仅各自 TOP, 不对齐 — 符号集不同)
    for label, prof in (("mixed", mixed_prof), ("ref", ref_prof)):
        entry = prof.get("perf_record")
        if isinstance(entry, dict) and "hot_functions" in entry:
            cmp[f"hot_functions_{label}"] = entry["hot_functions"][:15]

    # 工具缺失标注
    for label, prof in (("mixed", mixed_prof), ("ref", ref_prof)):
        for tool in ("strace", "perf", "time_v", "perf_record"):
            entry = prof.get(tool)
            if isinstance(entry, dict) and "missing" in entry:
                cmp.setdefault("missing_tools", {})[f"{label}.{tool}"] = \
                    entry["missing"]

    return cmp


def run_diagnostics(hot_decks: list[dict], mixed: Path, ref: Path,
                    work_root: Path, timeout: int, extra: bool = False,
                    progress: bool = True) -> dict:
    """对热点 deck 列表逐个做双二进制诊断。"""
    diag: dict = {"tools": {k: str(v) if v else "MISSING"
                            for k, v in _TOOLS.items()}}
    for h in hot_decks:
        deck = h["deck"]
        if progress:
            print(f"  [D] {deck}", file=sys.stderr)
        m_prof = profile_deck(mixed, deck, work_root, timeout, extra=extra)
        r_prof = profile_deck(ref, deck, work_root, timeout, extra=extra)
        diag[deck] = {
            "mixed_wall": h.get("mixed_wall"),
            "ref_wall": h.get("ref_wall"),
            "ratio": h.get("ratio"),
            "profile_mixed": m_prof,
            "profile_ref": r_prof,
            "comparison": compare_profile(m_prof, r_prof),
        }
    return diag


def render_markdown(report: dict, out_path: Path) -> str:
    L: list[str] = []
    ap = L.append
    ap(f"# MYSTRAN 纯 Fortran vs 混合版 (f2c_state) 时间对比")
    ap(f"")
    ap(f"- 生成: {report['generated']}")
    ap(f"- 状态: {report['state']}")
    ap(f"- 混合版二进制: `{report['binaries']['mixed']}`")
    ap(f"- 纯 Fortran 参考: `{report['binaries']['ref']}`")
    ap(f"- 重复: {report['params']['repeat']} 轮 (交错), "
       f"Phase-B 阈值: {report['params']['min_time']}s, "
       f"timeout: {report['params']['timeout']}s")
    ap(f"")
    t = report["totals"]
    ap(f"## 汇总")
    ap(f"")
    ap(f"| 指标 | 纯 Fortran | 混合版 | 混合/纯 |")
    ap(f"|------|-----------|--------|---------|")
    ap(f"| 总 wall 时间 (s) | {t['fort_total_wall']} | "
       f"{t['mixed_total_wall']} | **{t['total_ratio']}x** |")
    ap(f"| 总 CPU 时间 (s) | {t['fort_total_cpu']} | "
       f"{t['mixed_total_cpu']} | {t['cpu_ratio']}x |")
    ap(f"| 有效 deck 数 | {t['decks_valid']} | {t['decks_valid']} | |")
    ap(f"| 排除 deck 数 | {t['decks_excluded']} | | |")
    ap(f"")
    p = report["parity"]
    ap(f"## Parity 判定: **{p['verdict']}**")
    ap(f"")
    ap(f"- 总比值 {t['total_ratio']}x vs 目标 `<= {p['target_ratio']}x`: "
       f"{'✓' if p['total_within_target'] else '✗ FAIL'}")
    ap(f"- 所有 deck 比值 `<= {p['max_deck_ratio']}x`: "
       f"{'✓' if p['all_decks_within_max'] else '✗ FAIL'}")
    ap(f"- 目标: 混合版 benchmark 效率与纯 Fortran 相当")
    ap(f"")
    ap(f"## 最慢 deck TOP {len(report['hot_top'])} (按混合版 wall)")
    ap(f"")
    ap(f"| deck | 混合 (s) | 纯 Fortran (s) | 比值 |")
    ap(f"|------|----------|----------------|------|")
    for h in report["hot_top"]:
        ap(f"| {h['deck']} | {_fmt(h['mixed_wall'])} | "
           f"{_fmt(h['ref_wall'])} | {_fmt(h['ratio'])}x |")
    ap(f"")
    ap(f"## 比值劣化 TOP {len(report['worst_ratio_top'])} (混合/纯)")
    ap(f"")
    ap(f"| deck | 比值 | 混合 (s) | 纯 Fortran (s) |")
    ap(f"|------|------|----------|----------------|")
    for w in report["worst_ratio_top"]:
        ap(f"| {w['deck']} | {_fmt(w['ratio'])}x | {_fmt(w['mixed_wall'])} | "
           f"{_fmt(w['ref_wall'])} |")
    ap(f"")
    if report["excluded"]:
        ap(f"## 排除的 deck (任一端失败)")
        ap(f"")
        ap(f"| deck | 混合版 | 纯 Fortran |")
        ap(f"|------|--------|-----------|")
        for e in report["excluded"]:
            ap(f"| {e['deck']} | {e['mixed']} | {e['ref']} |")
        ap(f"")

    # ── 工具诊断 (strace / perf) ──────────────────────────
    diag = report.get("diagnostics") or {}
    if diag:
        ap(f"## 工具诊断 (strace / perf / time -v / perf record) — 热点 deck 深挖")
        ap(f"")
        tools = diag.get("tools", {})
        for k in sorted(tools):
            v = tools.get(k)
            ap(f"- {k}: `{v}`" + ("" if v and v != "MISSING" else " ⚠ 缺失"))
        ap(f"")
        for deck, d in diag.items():
            if deck == "tools":
                continue
            cmp_ = d.get("comparison", {})
            sc = cmp_.get("syscall_totals", {})
            ap(f"### {deck}")
            ap(f"")
            ap(f"- 耗时: 混合 {d.get('mixed_wall')}s vs 纯 "
               f"{d.get('ref_wall')}s ({d.get('ratio')}x)")
            if sc:
                ap(f"- syscall 总数: 混合 **{sc.get('mixed', 0)}** vs "
                   f"纯 **{sc.get('ref', 0)}** "
                   f"(差 {sc.get('mixed', 0) - sc.get('ref', 0):+d})")
            if cmp_.get("missing_tools"):
                ap(f"- ⚠ 工具缺失: {cmp_['missing_tools']}")
            ap(f"")
            # syscall delta 表
            sdt = cmp_.get("syscall_delta_top") or []
            if sdt:
                ap(f"| syscall | 混合版 calls | 纯 Fortran calls | delta |")
                ap(f"|---------|-------------|-----------------|-------|")
                for r in sdt:
                    ap(f"| {r['syscall']} | {r['mixed']} | {r['ref']} | "
                       f"{r['delta']:+d} |")
                ap(f"")
            # perf 指标表
            pm = cmp_.get("perf_metrics") or {}
            if pm:
                ap(f"| perf 指标 | 混合版 | 纯 Fortran |")
                ap(f"|-----------|--------|-----------|")
                for k, v in pm.items():
                    ap(f"| {k} | {v.get('mixed')} | {v.get('ref')} |")
                ap(f"")
            # rusage 拆分
            ru = cmp_.get("rusage") or {}
            if ru:
                ap(f"| rusage | 混合版 | 纯 Fortran |")
                ap(f"|--------|--------|-----------|")
                for k, v in ru.items():
                    ap(f"| {k} | {v.get('mixed')} | {v.get('ref')} |")
                ap(f"")
            # 热点函数 (perf record)
            for label, title in (("mixed", "混合版"), ("ref", "纯 Fortran")):
                hf = cmp_.get(f"hot_functions_{label}") or []
                prof = d.get(f"profile_{label}") or {}
                pr = prof.get("perf_record") or {}
                fg = pr.get("flamegraph")
                if hf or fg:
                    suffix = f" ([火焰图]({fg}))" if fg else ""
                    ap(f"**{title} CPU 热点函数 TOP {len(hf)}** (perf record){suffix}")
                    ap(f"")
                if hf:
                    ap(f"| overhead % | samples | symbol |")
                    ap(f"|-----------|---------|--------|")
                    for r in hf:
                        ap(f"| {r['overhead_pct']} | {r['samples']} | "
                           f"`{r['symbol']}` |")
                    ap(f"")
            ap(f"")
    ap(f"---")
    ap(f"*完整逐 deck 数据见同目录 `report.json` / `times.csv`*")
    return "\n".join(L)


def write_csv(report: dict, out_path: Path) -> None:
    with open(out_path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["deck", "mixed_ok", "mixed_wall", "mixed_cpu",
                    "ref_ok", "ref_wall", "ref_cpu", "ratio"])
        for r in report["per_deck"]:
            w.writerow([
                r["deck"], r["mixed_ok"],
                _fmt(r["mixed_wall"]) if r["mixed_wall"] is not None else "",
                _fmt(r["mixed_cpu"]) if r["mixed_cpu"] is not None else "",
                r["ref_ok"],
                _fmt(r["ref_wall"]) if r["ref_wall"] is not None else "",
                _fmt(r["ref_cpu"]) if r["ref_cpu"] is not None else "",
                _fmt(r["ratio"]) if r.get("ratio") is not None else "",
            ])


def main() -> None:
    ap = argparse.ArgumentParser(description="MYSTRAN 纯 vs 混合 时间对比")
    ap.add_argument("-x", "--mixed-exe", type=Path, default=DEFAULT_MIXED,
                    help="混合版二进制 (默认 build_mystran/curr/bin/mystran)")
    ap.add_argument("-r", "--ref-exe", type=Path, default=DEFAULT_REF,
                    help="纯 Fortran 参考二进制 (默认 build_mystran/fort_ref/bin/mystran)")
    ap.add_argument("--build-dir", type=Path, default=DEFAULT_BUILD_DIR,
                    help="结果输出目录 (默认 build_mystran)")
    ap.add_argument("--repeat", type=int, default=3,
                    help="Phase-B 交错重复轮数 (默认 3)")
    ap.add_argument("--min-time", type=float, default=0.05,
                    help="进入 Phase-B 的参考端最小 wall 秒数 (默认 0.05)")
    ap.add_argument("--timeout", type=int, default=180,
                    help="单 deck 超时秒数 (默认 180,低于 60 会被抬到 60)")
    ap.add_argument("--target-ratio", type=float, default=1.15,
                    help="parity 总比值阈值 (默认 1.15)")
    ap.add_argument("--max-deck-ratio", type=float, default=2.0,
                    help="单 deck 比值上限 (默认 2.0)")
    ap.add_argument("--top", type=int, default=10, help="TOP N (默认 10)")
    ap.add_argument("--deck-dir", "-d", type=str, default=None,
                    help="只跑 decks 下该相对路径前缀的 deck")
    ap.add_argument("--quick", action="store_true",
                    help="跳过 Phase-B,只做 Phase-A 单跑")
    ap.add_argument("--label", type=str, default=None,
                    help="报告标签 (默认取时间戳)")
    ap.add_argument("--rebuild-mixed", action="store_true",
                    help="先按当前 f2c_state.json 重建混合版二进制 "
                         "(Release, 写入 build_mystran/curr)")
    ap.add_argument("--rebuild-ref", action="store_true",
                    help="先重建纯 Fortran 参考二进制 (Release, 写入 "
                         "build_mystran/origin_release)")
    ap.add_argument("--jobs", type=int, default=None,
                    help="重建时的并行任务数 (默认用机器核数)")
    ap.add_argument("--diagnose", type=int, default=5, metavar="N",
                    help="对最慢 TOP N deck 做 strace/perf 工具诊断 "
                         "(默认 5, 0 = 关闭)")
    ap.add_argument("--no-diagnose", dest="diagnose", action="store_const",
                    const=0, help="关闭工具诊断")
    ap.add_argument("--extra", action="store_true",
                    help="加跑 ltrace + callgrind (开销大: 10-50x, "
                         "仅在深挖单个热点时用)")
    ap.add_argument("--build-mode", choices=["release", "relwithdebinfo"],
                    default="release",
                    help="重建二进制的构建模式 (默认 release; 需要火焰图"
                         "符号时用 relwithdebinfo = -O2 -g)")
    args = ap.parse_args()

    per_deck_timeout = max(args.timeout, 60)

    mixed = args.mixed_exe.resolve()
    ref = args.ref_exe.resolve()

    # ── 可选重建 ─────────────────────────────────────────────
    # 混合版: 构建到 build_mystran/curr (与 EDD 约定一致)。
    # 纯 Fortran 参考: 构建到临时目录后把 exe 复制到
    # origin_release/bin/mystran (与 ensure_origin 的约定一致)。
    if args.rebuild_mixed:
        if not STATE_FILE.exists():
            print(f"{_C['red']}ERROR: 找不到状态文件: {STATE_FILE}{_C['reset']}",
                  file=sys.stderr)
            sys.exit(1)
        print(f"{_C['cyan']}重建混合版 (按当前 f2c_state.json, 写入 curr)...{_C['reset']}")
        cmd = [sys.executable, str(BUILD_SCRIPT),
               "--config", str(MYSTRAN_CONFIG),
               "--build-dir", str(DEFAULT_BUILD_DIR / "curr"),
               "--f2c-state", str(STATE_FILE),
               "--mode", args.build_mode]
        if args.jobs:
            cmd += ["-j", str(args.jobs)]
        r = subprocess.run(cmd, cwd=PROJECT_ROOT)
        if r.returncode != 0:
            print(f"{_C['red']}ERROR: 混合版重建失败{_C['reset']}",
                  file=sys.stderr)
            sys.exit(1)
        print(f"{_C['green']}混合版重建完成{_C['reset']}")

    if args.rebuild_ref:
        print(f"{_C['cyan']}重建纯 Fortran 参考 (Release)...{_C['reset']}")
        tmp_build = DEFAULT_BUILD_DIR / f"_timebench_ref_tmp"
        cmd = [sys.executable, str(BUILD_SCRIPT),
               "--config", str(MYSTRAN_CONFIG),
               "--build-dir", str(tmp_build),
               "--mode", args.build_mode]
        if args.jobs:
            cmd += ["-j", str(args.jobs)]
        r = subprocess.run(cmd, cwd=PROJECT_ROOT)
        if r.returncode != 0:
            print(f"{_C['red']}ERROR: 纯 Fortran 参考重建失败{_C['reset']}",
                  file=sys.stderr)
            sys.exit(1)
        exe_src = tmp_build / "bin" / "mystran"
        if not exe_src.exists():
            print(f"{_C['red']}ERROR: 重建后找不到 exe: {exe_src}{_C['reset']}",
                  file=sys.stderr)
            sys.exit(1)
        ref_dst = DEFAULT_BUILD_DIR / "origin_release" / "bin" / "mystran"
        ref_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(exe_src, ref_dst)
        shutil.rmtree(tmp_build, ignore_errors=True)
        print(f"{_C['green']}纯 Fortran 参考重建完成 → {ref_dst}{_C['reset']}")

    for exe in (mixed, ref):
        if not exe.exists():
            print(f"{_C['red']}ERROR: 二进制不存在: {exe}{_C['reset']}",
                  file=sys.stderr)
            print(f"  可用 --rebuild-mixed / --rebuild-ref 重建。", file=sys.stderr)
            sys.exit(1)

    state = _load_state()
    decks = _plan_decks()
    if args.deck_dir:
        prefix = args.deck_dir.strip("/")
        # 前缀匹配三种形态: "dir/subdir"、"dir/subdir/deck"、"deck"、
        # "deck.bdf" (deck 相对路径是 "deck.bdf")
        decks = [d for d in decks
                 if d.startswith(prefix + "/")
                 or d.startswith(prefix + ".")
                 or d == prefix
                 or d.rsplit("/", 1)[-1].startswith(prefix + ".")]

    ts = time.strftime("%Y%m%d_%H%M%S")
    label = args.label or ts
    out_dir = args.build_dir / "timebench" / label
    out_dir.mkdir(parents=True, exist_ok=True)
    work_root = out_dir / "work"

    print(f"{_C['cyan']}MYSTRAN TimeBench{_C['reset']}")
    print(f"  状态: {_state_summary(state)}")
    print(f"  混合版: {mixed}")
    print(f"  纯 Fortran: {ref}")
    print(f"  decks: {len(decks)}")
    print(f"  输出: {out_dir}")
    print()

    t0 = time.monotonic()
    per_deck, slow = phase_a(mixed, ref, decks, work_root,
                             per_deck_timeout, args.min_time)
    print(f"  Phase A 完成, 需 Phase B 的慢 deck: {len(slow)}")

    b_acc: dict = {}
    if not args.quick and slow:
        b_acc = phase_b(mixed, ref, slow, work_root, per_deck_timeout,
                        args.repeat)

    report = build_report(per_deck, b_acc, decks, args)
    t = report["totals"]
    print()
    print(f"  Phase A+B 耗时: {time.monotonic() - t0:.1f}s")
    print(f"  有效 deck: {t['decks_valid']} / {t['decks_total']}")
    print(f"  纯 Fortran 总 wall: {t['fort_total_wall']}s")
    print(f"  混合版 总 wall:    {t['mixed_total_wall']}s")
    print(f"  总比值: {t['total_ratio']}x  "
          f"({'PASS' if report['parity']['verdict'] == 'PASS' else 'FAIL'})")

    # ── 工具诊断: 对热点 TOP N deck 采 strace/perf ────────
    diag: dict = {}
    if args.diagnose > 0 and report["hot_top"]:
        print()
        print(f"  工具诊断 (strace={bool(_TOOLS['strace'])}, "
              f"perf={bool(_TOOLS['perf'])}): TOP {args.diagnose} deck ...")
        diag = run_diagnostics(report["hot_top"][:args.diagnose],
                               mixed, ref, work_root, per_deck_timeout,
                               extra=args.extra)
        report["diagnostics"] = diag
        # 控制台摘要: 最大 syscall delta
        for deck, d in diag.items():
            cmp_ = d.get("comparison", {})
            sc = cmp_.get("syscall_totals")
            if sc:
                print(f"    {deck}: syscall {sc['mixed']} vs {sc['ref']}"
                      f" (混合版)")
            pm = cmp_.get("perf_metrics")
            if pm and "instructions" in pm:
                mi, ri = pm["instructions"]["mixed"], pm["instructions"]["ref"]
                if mi and ri:
                    try:
                        r_ = float(mi.replace(",", "")) / \
                             float(ri.replace(",", ""))
                        print(f"      instructions 比值: {r_:.2f}x")
                    except (ValueError, ZeroDivisionError):
                        pass

    md = render_markdown(report, out_dir / "report.md")
    (out_dir / "report.md").write_text(md)
    with open(out_dir / "report.json", "w") as f:
        json.dump(report, f, indent=2)
    write_csv(report, out_dir / "times.csv")
    print(f"  报告: {out_dir / 'report.md'}")
    print(f"         {out_dir / 'report.json'}")
    print(f"         {out_dir / 'times.csv'}")

    sys.exit(0 if report["parity"]["verdict"] == "PASS" else 2)


if __name__ == "__main__":
    main()
