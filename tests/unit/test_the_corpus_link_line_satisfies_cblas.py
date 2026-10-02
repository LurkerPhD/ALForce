"""语料可执行文件必须能解析 `cblas_*`,且不能因此顶掉语料自己的 BLAS。

## 为什么需要这条

`f2c::matmul` 把 REAL*4/REAL*8/COMPLEX*8/COMPLEX*16 派发到 CBLAS 入口
(`src/runtime/array_intrinsics_v2.h`)。语料自带的 Fortran BLAS 导出的是
`dgemm_`,**不是** C 接口,所以转换后调用 MATMUL 的单元会留下一个未定义的
`cblas_dgemm`,而语料的链接行里没有任何东西能解析它 —— 链接失败。

实测规模:`build_mystran/curr/CMakeLists.txt` 与 `build_lapack/curr/` 里
BLAS 源文件各 2854 / 2301 处引用,**没有一个** `cblas_*`;NASTRAN 0 处。
三语料 `driver_pair` 都是 `gfortran->g++`,即 OpenBLAS 可加载。

## 顺序是硬约束,不是整洁问题

vendored OpenBLAS **同时导出 `dgemm_`**。语料自带的 BLAS 是**逐单元的静态库**,
链接器只抽取仍未解析符号所对应的成员。所以谁先被问,谁就赢:

    实测(两库链接,语料归档在前)  → 语料自己的 dgemm_ 胜
    实测(OpenBLAS 在前)          → OpenBLAS 胜,且**静默**(无诊断、无重符号错)

因此 BLAS 必须**落在链接行末尾**(语料库之后)。这条一旦写成"存在即可",
那个静默替换就无人守护。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from scripts_v2.private_protocol import TREE, CompileEntry, Product, Protocol


def _unit(stem: str) -> CompileEntry:
    return CompileEntry(
        directory=TREE, command=f'gfortran -c {stem}.f -o {stem}.o',
        file=f'{TREE}/{stem}.f', output=f'{TREE}/{stem}.o',
        stem=stem, provides=(), uses=(), variant='fortran')


@pytest.fixture()
def checkout(tmp_path):
    """一个最小 checkout:`<root>/src` 是 runtime_include,BLAS 在它旁边。"""
    root = tmp_path / 'repo'
    (root / 'src').mkdir(parents=True)
    blas_dir = root / '3rd' / 'openblas' / 'lib'
    blas_dir.mkdir(parents=True)
    (blas_dir / 'libopenblas.so').write_bytes(b'\x7fELF placeholder')
    return root


def _protocol(blas: str) -> Protocol:
    """一个归档 + 一个可执行文件,像 NASTRAN/LAPACK 的形态。"""
    return Protocol(
        compilation=[_unit('work'), _unit('main')],
        products=[
            Product(output=f'{TREE}/lib/libcore.a', kind='archive',
                    members=('work',)),
            Product(output=f'{TREE}/bin/app', kind='exe', driver='gfortran',
                    objects=('main',), libs=(f'{TREE}/lib/libcore.a',)),
        ],
    )


def _link_lines(text: str) -> dict[str, list[str]]:
    """`{target: [该目标 target_link_libraries 的每个实参]}`。"""
    out: dict[str, list[str]] = {}
    for m in re.finditer(r'target_link_libraries\((_prod_\d+)\s+PRIVATE\s+([^)]*)\)',
                         text):
        out.setdefault(m.group(1), []).extend(re.findall(r'"([^"]*)"', m.group(2)))
    return out


def _render(checkout: Path, tmp_path: Path) -> str:
    from scripts_v2.flat_cmake import flat_cmake
    out = flat_cmake(_protocol(str(checkout / '3rd' / 'openblas' / 'lib'
                                   / 'libopenblas.so')),
                     tree=tmp_path / 't',
                     runtime_include=str(checkout / 'src'))
    return Path(out).read_text()


# 夹具的 products 顺序:0 = 归档,1 = 可执行文件。`_lib_ref` 对**本构建产出的**
# 归档返回目标名(`_prod_0`)而不是路径,所以按 product 下标定位,不按文件名。
_ARCHIVE, _EXE = '_prod_0', '_prod_1'


def test_the_executable_resolves_cblas(checkout, tmp_path):
    """生成码调用 CBLAS,所以可执行文件的链接行必须带上 vendored BLAS。"""
    lines = _link_lines(_render(checkout, tmp_path))
    assert lines, '没有任何 target_link_libraries —— 断言会基于空集通过'

    assert _EXE in lines, f'{_EXE} 没有链接行(夹具形态已变): {sorted(lines)}'
    assert any('openblas' in a for a in lines[_EXE]), (
        f'{_EXE} 的链接行没有 OpenBLAS,而生成码里是 cblas_* 调用 —— '
        f'语料自带的 Fortran BLAS 只导出 dgemm_,解析不了它。'
        f'实测后果是 `undefined reference to cblas_dgemm`\n  {lines[_EXE]}')


def test_the_blas_is_last_so_the_corpus_keeps_its_own(checkout, tmp_path):
    """BLAS 必须**排在语料自己的库之后** —— 否则 OpenBLAS 会静默顶替它的 dgemm_。

    这是实测结论,不是风格偏好:两库顺序一换,同一个 `dgemm_` 就换了归属,
    且不产生任何诊断。
    """
    lines = _link_lines(_render(checkout, tmp_path))
    args = lines.get(_EXE, [])
    blas_at = [i for i, a in enumerate(args) if 'openblas' in a]
    archive_at = [i for i, a in enumerate(args) if a == _ARCHIVE]
    assert blas_at, f'前一条断言已覆盖;这里要的是顺序,而它不在: {args}'
    assert archive_at, f'语料自己的库不在链接行上,顺序无从谈起: {args}'
    assert min(blas_at) > max(archive_at), (
        f'{_EXE} 把 OpenBLAS 放在了语料自己的库之前。OpenBLAS 也导出 dgemm_,'
        f'而语料的 BLAS 是逐单元的静态库 —— 链接器只抽取仍未解析的成员,'
        f'所以语料那份会被静默替换掉(实测无任何诊断)。\n  {args}')


def test_a_checkout_without_the_blas_still_configures(tmp_path):
    """没有 vendored BLAS 时仍要能生成 —— 但不许**静默**降级。

    本模块不定义 `F2C_NO_BLAS`(那是每目标的 C++ 编译选项),所以调用照旧
    发射,链接会点名 `cblas_dgemm` 失败。判据是"配置成功",不是"构建成功"。
    """
    root = tmp_path / 'noblas'
    (root / 'src').mkdir(parents=True)
    from scripts_v2.flat_cmake import flat_cmake
    out = flat_cmake(_protocol(str(root / '3rd' / 'openblas' / 'lib'
                                   / 'libopenblas.so')),
                     tree=tmp_path / 't2', runtime_include=str(root / 'src'))
    text = Path(out).read_text()
    assert 'openblas' not in text, '文件不存在却仍被写进链接行'
