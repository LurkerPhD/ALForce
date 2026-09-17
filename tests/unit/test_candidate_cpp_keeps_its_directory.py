"""同名不同目录的转换结果不能被张冠李戴。

LAPACK 里有三份**内容不同**的 `ilaenv.f`：库的一份在 `SRC/`，两个测试树各一份
（`TESTING/LIN/`、`TESTING/EIG/`）。测试树那两份定义 `ILAENV` 与
`ILAENV2STAGE`，**没有** `IPARMQ`；`SRC/` 那份反过来要调 `IPARMQ`。

`_find_cpp_in_candidates` 把状态键（`TESTING/LIN/ilaenv.f`）压成 basename
（`Path(stem).stem` = `ilaenv`），再取 `rglob` 的**第一个**同名命中 —— 于是
`TESTING/LIN/ilaenv.f` 采用了 `SRC/` 的转换结果。overlay 里三个路径下摆着同
一份转换产物，用它的 TU 调的是库里的 `ILAENV2STAGE`，而它自己的源码调的是测试
树的那份：

    TESTING/LIN/ilaenv.cpp:548: error: 'iparmq_' was not declared in this scope
    _ret_ilaenv_ = F2C_ABI_PROC(iparmq)(...)

同一个文件里 `_find_cpp_destination`（overlay 一侧）的注释已经把规则写清楚了：
"*stem* 是状态键（`INSTALL/ilaver.f`），它自己的目录就是答案，不需要搜索"。
候选树这一侧没有照同一条规则写。
"""

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _builder():
    spec = importlib.util.spec_from_file_location(
        'lapack_builder_candidates_under_test',
        ROOT / '.github/skills/lapack-build/scripts/build_lapack.py')
    mod = importlib.util.module_from_spec(spec)
    sys.modules['lapack_builder_candidates_under_test'] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope='module')
def bl():
    return _builder()


def _candidates(tmp_path: Path) -> Path:
    """A candidates tree shaped like LAPACK's: three same-named ``ilaenv.cpp``."""
    cand = tmp_path / 'cpp_candidates'
    for rel in ('SRC/ilaenv.cpp', 'TESTING/LIN/ilaenv.cpp',
                'TESTING/EIG/ilaenv.cpp',
                'SRC/lapack_64_sources/ilaenv_64.cpp'):
        p = cand / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f'// conversion of {rel}\n')
    return cand


def test_same_named_conversion_comes_from_its_own_directory(bl, tmp_path):
    """`TESTING/LIN/ilaenv.f` 必须拿到 `TESTING/LIN/ilaenv.cpp`。

    这是**内容**问题，不是排版问题：三个文件的转换结果不同，拿错的那份会让
    TU 调一个它自己没声明的符号（`iparmq_`）。
    """
    cand = _candidates(tmp_path)
    got = bl._find_cpp_in_candidates(cand, 'TESTING/LIN/ilaenv.f')
    assert got is not None, "测试树里的 ilaenv.f 有转换产物，必须能找到"
    assert got == cand / 'TESTING/LIN/ilaenv.cpp', (
        "状态键自带目录，就该在自己的目录里取；按 basename 取第一个同名命中会"
        "把 SRC/ 的转换结果塞给测试树。"
        f"实际拿到: {got}")


def test_same_named_conversion_in_a_generated_subdir(bl, tmp_path):
    """`SRC/` 与 `SRC/lapack_64_sources/` 是同一目录下的同名兄弟，也要分开。

    i8 镜像的参数类型是 `f2c_i8`，原件是 `f2c_i4` —— 拿错了声明就对不上
    （`alaerh_64.cpp:73: '_f2c_len_subnam_safe' was not declared`）。
    """
    cand = _candidates(tmp_path)
    got = bl._find_cpp_in_candidates(cand, 'SRC/lapack_64_sources/ilaenv_64.f')
    assert got == cand / 'SRC/lapack_64_sources/ilaenv_64.cpp', (
        f"实际拿到: {got}")


def test_directory_is_the_answer_not_a_search_order(bl, tmp_path):
    """目录里有就是答案 —— 不能因为别的目录里也有同名文件而答不出来。

    basename 回退只在**没有**目录信息时才有意义；带上目录的调用一旦回退，
    就成了"随便挑一个"，正是本条要禁止的。
    """
    cand = tmp_path / 'cpp_candidates'
    # 只有一份，且在 SRC/ —— 连它都必须在自己的目录里被找到
    p = cand / 'SRC' / 'ilaenv.cpp'
    p.parent.mkdir(parents=True)
    p.write_text('// only one\n')
    assert bl._find_cpp_in_candidates(cand, 'SRC/ilaenv.f') == p


def test_bare_stem_fallback_only_when_the_name_is_unique(bl, tmp_path):
    """不带目录的老调用保持可用，但只在同名文件**唯一**时。

    候选树里同名多份时，回退必须放弃（答 None），不能"随便挑一个"。
    """
    cand = _candidates(tmp_path)
    # 树里有三份 ilaenv.cpp，唯一性不成立 → 裸 stem 不许命中
    assert bl._find_cpp_in_candidates(cand, 'ilaenv.f') is None, (
        "树上同名的不止一份时，裸 stem 无法判定要哪一份，必须放弃而不是挑一个")
    # 树里根本没有的，当然也不能凭空命中
    assert bl._find_cpp_in_candidates(cand, 'iparmq.f') is None, (
        "候选树里没有 iparmq.cpp —— 回退不能造出命中")

    only = tmp_path / 'solo'
    (only / 'a').mkdir(parents=True)
    (only / 'a' / 'unique.cpp').write_text('// x\n')
    assert bl._find_cpp_in_candidates(only, 'unique.f') == only / 'a' / 'unique.cpp'
