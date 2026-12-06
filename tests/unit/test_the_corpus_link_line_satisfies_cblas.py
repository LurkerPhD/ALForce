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

pytest.importorskip("alcorpora.private_protocol")
from alcorpora.private_protocol import TREE, CompileEntry, Product, Protocol


def _unit(stem: str) -> CompileEntry:
    return CompileEntry(
        directory=TREE, command=f'gfortran -c {stem}.f -o {stem}.o',
        file=f'{TREE}/{stem}.f', output=f'{TREE}/{stem}.o',
        stem=stem, provides=(), uses=(), language='fortran')


@pytest.fixture()
def checkout(tmp_path):
    """一个最小 checkout:`<root>/src` 是 runtime_include,BLAS 在它旁边。"""
    root = tmp_path / 'repo'
    (root / 'src').mkdir(parents=True)
    blas_dir = root / '3rd' / 'openblas' / 'lib'
    blas_dir.mkdir(parents=True)
    (blas_dir / 'libopenblas.so').write_bytes(b'\x7fELF placeholder')
    return root


def _protocol(blas: str = '') -> Protocol:
    """一个归档 + 一个可执行文件,像 NASTRAN/LAPACK 的形态。

    链接行是协议记录的 `command` 逐字重放:`@{objects}` 由生成器展开为被选中
    单元的产物,语料自带的归档在内、vendored BLAS 落在**末尾**(当它存在时)。
    见 `test_the_executable_resolves_cblas` 里关于"顺序由谁决定"的说明。
    """
    tail = f' "{blas}"' if blas else ''
    return Protocol(
        compilation=[_unit('work'), _unit('main')],
        products=[
            Product(output=f'{TREE}/lib/libcore.a', kind='archive',
                    stems=('work',),
                    command=f'ar rcs {TREE}/lib/libcore.a @{{objects}}'),
            Product(output=f'{TREE}/bin/app', kind='exe', driver='gfortran',
                    stems=('main',),
                    command=(f'gfortran @{{objects}} {TREE}/lib/libcore.a'
                             f'{tail} -o {TREE}/bin/app')),
        ],
    )


def _exe_link_args(text: str) -> list[str]:
    """可执行文件 `add_custom_command` 的 COMMAND 行上的每个实参。

    重放没有 CMake target:产品是一条 `add_custom_command`,其链接行是最后
    一条 `COMMAND`(前面两条是 make_directory)。
    """
    block = re.search(r'add_custom_command\(OUTPUT "[^"]*/bin/app"(.*?)'
                      r'VERBATIM\)', text, re.S)
    assert block, '可执行文件没有链接命令 —— 断言会基于空集通过'
    commands = [line for line in block.group(1).splitlines()
                if line.strip().startswith('COMMAND')]
    link = commands[-1]
    return re.findall(r'"([^"]*)"', link)


def _render(checkout: Path, tmp_path: Path) -> str:
    """渲染成生成器吃的那一个形态协议(单形态,无 state)。"""
    from alcorpora.flat_cmake import flat_cmake
    from scripts_v2.edd.flip import select
    blas = str(checkout / '3rd' / 'openblas' / 'lib' / 'libopenblas.so')
    proto = _protocol(blas if Path(blas).is_file() else '')
    single = select(proto, {}, default='fortran').as_protocol(proto)
    out = flat_cmake(single, tree=tmp_path / 't',
                     extra_includes=[str(checkout / 'src')])
    return Path(out).read_text()


def test_the_executable_resolves_cblas(checkout, tmp_path):
    """生成码调用 CBLAS,所以可执行文件的链接行必须带上 vendored BLAS。

    重放不重推导链接行 —— 它就是协议记录的那条,逐字重放。所以"BLAS 在
    链接行上"是**协议**的属性,生成器的职责是把它原样发射出来。
    """
    args = _exe_link_args(_render(checkout, tmp_path))
    assert args, '可执行文件没有链接行'
    assert any('openblas' in a for a in args), (
        f'链接行没有 OpenBLAS,而生成码里是 cblas_* 调用 —— '
        f'语料自带的 Fortran BLAS 只导出 dgemm_,解析不了它。'
        f'实测后果是 `undefined reference to cblas_dgemm`\n  {args}')


def test_the_blas_is_last_so_the_corpus_keeps_its_own(checkout, tmp_path):
    """BLAS 必须**排在语料自己的库之后** —— 否则 OpenBLAS 会静默顶替它的 dgemm_。

    这是实测结论,不是风格偏好:两库顺序一换,同一个 `dgemm_` 就换了归属,
    且不产生任何诊断。重放逐字发射记录的命令,所以这个顺序必须一路存活到
    生成的文件里。
    """
    args = _exe_link_args(_render(checkout, tmp_path))
    blas_at = [i for i, a in enumerate(args) if 'openblas' in a]
    archive_at = [i for i, a in enumerate(args) if a.endswith('/libcore.a')]
    assert blas_at, f'前一条断言已覆盖;这里要的是顺序,而它不在: {args}'
    assert archive_at, f'语料自己的库不在链接行上,顺序无从谈起: {args}'
    assert min(blas_at) > max(archive_at), (
        f'OpenBLAS 被放在了语料自己的库之前。OpenBLAS 也导出 dgemm_,'
        f'而语料的 BLAS 是逐单元的静态库 —— 链接器只抽取仍未解析的成员,'
        f'所以语料那份会被静默替换掉(实测无任何诊断)。\n  {args}')


def test_a_checkout_without_the_blas_still_configures(tmp_path):
    """没有 vendored BLAS 时仍要能生成 —— 但不许**静默**降级。

    本模块不定义 `F2C_NO_BLAS`(那是每目标的 C++ 编译选项),所以调用照旧
    发射,链接会点名 `cblas_dgemm` 失败。判据是"配置成功",不是"构建成功"。
    """
    root = tmp_path / 'noblas'
    (root / 'src').mkdir(parents=True)
    from alcorpora.flat_cmake import flat_cmake
    from scripts_v2.edd.flip import select
    proto = _protocol('')            # 文件不存在,BLAS 不在链接行上
    single = select(proto, {}, default='fortran').as_protocol(proto)
    out = flat_cmake(single, tree=tmp_path / 't2',
                     extra_includes=[str(root / 'src')])
    text = Path(out).read_text()
    assert 'openblas' not in text, '文件不存在却仍被写进链接行'
