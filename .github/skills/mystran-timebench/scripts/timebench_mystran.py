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
from pathlib import Path

# 复用 benchmark_mystran 的 deck 发现 (read_deck_files)
_BENCH_SCRIPTS = Path(__file__).resolve().parent.parent.parent.parent.parent \
    / ".github" / "skills" / "mystran-benchmark" / "scripts"
sys.path.insert(0, str(_BENCH_SCRIPTS))
from benchmark_mystran import read_deck_files, CASES_FILE, DECKS_ROOT  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent.parent
DEFAULT_BUILD_DIR = PROJECT_ROOT / "build_mystran"
STATE_FILE = DEFAULT_BUILD_DIR / "f2c_state.json"
DEFAULT_MIXED = DEFAULT_BUILD_DIR / "curr" / "bin" / "mystran"
DEFAULT_REF = DEFAULT_BUILD_DIR / "origin_release" / "bin" / "mystran"
BUILD_SCRIPT = PROJECT_ROOT / ".github" / "skills" / "mystran-build" / "scripts" / "build_mystran.py"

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


def run_one(exe: Path, deck_rel: str, work_root: Path,
            timeout: int) -> dict:
    """跑一个 deck,返回 {ok, reason, wall, cpu, f06}."""
    deck_path = DECKS_ROOT / deck_rel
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
               "--build-dir", str(DEFAULT_BUILD_DIR / "curr"),
               "--f2c-state", str(STATE_FILE),
               "--mode", "release", "--incremental"]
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
               "--build-dir", str(tmp_build),
               "--mode", "release"]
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
    decks = read_deck_files(CASES_FILE)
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
