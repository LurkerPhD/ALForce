"""Unit tests for deterministic LPT batch scheduling in src.pipeline._split_balanced."""

import random
from pathlib import Path

from alforce.pipeline import _split_balanced


def test_empty_and_small_edge_cases() -> None:
    assert _split_balanced([], 4, 4) == []
    items = [{"path": f"f{i}.f90"} for i in range(3)]
    assert _split_balanced(items, 4, 4) == [items]
    assert _split_balanced(items, 1, 1) == [[{"path": "f0.f90"}], [{"path": "f1.f90"}], [{"path": "f2.f90"}]]


def test_large_files_spread_across_separate_bins(tmp_path: Path) -> None:
    files = []
    # Two huge files and 6 tiny files; bsize=4 -> 2 batches of <=4.
    sizes = [100_000, 95_000, 100, 100, 100, 100, 100, 100]
    for idx, sz in enumerate(sizes):
        p = tmp_path / f"unit_{idx}.f90"
        p.write_bytes(b"x" * sz)
        files.append({"path": str(p)})

    batches = _split_balanced(files, bsize=4, jobs=2)
    assert len(batches) == 2
    assert all(len(b) <= 4 for b in batches)
    # The two huge files must be placed in different bins.
    huge0_bin = next(i for i, b in enumerate(batches) if files[0] in b)
    huge1_bin = next(i for i, b in enumerate(batches) if files[1] in b)
    assert huge0_bin != huge1_bin


def test_deterministic_regardless_of_input_order() -> None:
    weights = {f"u{i}.f90": (i % 5 + 1) * 1000 for i in range(12)}
    items = [{"path": name} for name in weights]

    baseline = _split_balanced(
        items,
        bsize=4,
        jobs=3,
        weight_fn=lambda it: weights[it["path"]],
    )

    rng = random.Random(42)
    for _ in range(5):
        shuffled = list(items)
        rng.shuffle(shuffled)
        got = _split_balanced(
            shuffled,
            bsize=4,
            jobs=3,
            weight_fn=lambda it: weights[it["path"]],
        )
        assert got == baseline


def test_plain_items_without_paths_supported() -> None:
    plain = list(range(10))
    batches = _split_balanced(plain, bsize=4, jobs=3)
    assert len(batches) == 3
    assert all(len(b) <= 4 for b in batches)
    assert sorted(x for b in batches for x in b) == plain
