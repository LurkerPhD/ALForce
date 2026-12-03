"""A COMMON block and a procedure may share a name across files.

Fortran keeps the two namespaces apart, so this is legal and NASTRAN-95 uses
it: `SUBROUTINE DRWAXS` lives in `mds/nastplot.f`, and `COMMON /DRWAXS/ G(12)`
in `bd/plotbd.f`, `mis/pcoord.f`, `mis/proces.f`.  gfortran never puts both in
one translation unit, so it is no problem — measured: `bin/nastplot` links
only `nastplot.o` and holds `T drwaxs_` (the procedure), while `plotbd.o`
holds `D drwaxs_` (the common storage).

alforce's SHARED header is what breaks it.  `common_blocks.h` declares the
storage for every block in the project, and `nastplot.cpp` includes that
header (it has COMMONs of its own), so one TU held both entities under one
linker name:

    nastplot.h:10: error: 'void drwaxs_(void*)' redeclared as different kind
                             of entity
    common_blocks.h:94: note: previous declaration 'char drwaxs_[48]'

Neither of the obvious fixes works.  Renaming the C++ identifier and pinning
the ABI symbol with an asm label leaves the same collision (the assembler
rejects two definitions of `drwaxs_` in one unit), and renaming only the data
in the header breaks the shared-storage contract for every other TU that
reads that block through `F2C_COMMON`.

So the header declares each block under a guard, and a TU that defines a
procedure of the same name opts out.  That is safe here because Fortran
forbids the same FILE from declaring both:

    a.f:3: Error: Global name 'drwaxs' at (1) is already being used as a
          COMMON at (2)

so the opting-out file never needed the block's storage to begin with.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
RUNTIME = REPO / 'src'


def test_a_common_and_a_procedure_of_one_name_compile(tmp_path):
    """Two files: one declares `COMMON /SHARED/`, one defines the procedure
    `SHARED`.  The file with the procedure must not see the block's storage.

    留在 unit, 不迁 e2e —— 判据是「生成码**编得过**」, 而 e2e 的链接步在这里
    本身就是非法 Fortran: COMMON 块名与过程名在链接期共用同一个符号
    (`shared_`)。实测把两个 TU 链成一个可执行文件后, **gfortran 自己的参考
    二进制就 SIGSEGV**(`CALL USER` 写 `G(1)=2.0` 写进了函数代码) —— 正如本
    文件开头所述, gfortran 从不把两者放进一个程序(NASTRAN 里 `nastplot.o`
    持过程、`plotbd.o` 持存储, 从不一起链接)。所以这里只有 `-fsyntax-only`,
    而 unit 是唯一能承载这个判据的类。"""
    src = tmp_path / 'src' / 'SRC'
    src.mkdir(parents=True, exist_ok=True)
    (src / 'use_common.f').write_text("""      SUBROUTINE USER
      COMMON /SHARED/ G(12)
      G(1) = 2.0
      END
""")
    (src / 'the_proc.f').write_text("""      SUBROUTINE SHARED (A)
      REAL A(12)
      A(1) = 1.0
      END
""")
    out = tmp_path / 'out'
    r = subprocess.run(
        ['python3', str(REPO / 'scripts_v2' / 'run_pipeline.py'), str(src),
         '-o', str(out)],
        capture_output=True, text=True, timeout=900)
    cpps = sorted(out.rglob('*.cpp'))
    assert cpps, ('no .cpp emitted:\n' + (r.stdout or '')[-1500:])

    cxx = shutil.which('c++') or shutil.which('g++')
    if cxx is None:
        pytest.skip('a C++ compiler is required')
    incs = [f'-I{out}', f'-I{RUNTIME}']
    for p in cpps:
        incs.append(f'-I{p.parent}')
    r2 = subprocess.run(
        [cxx, '-std=c++17', '-fsyntax-only', '-w', *incs,
         *[str(p) for p in cpps]],
        capture_output=True, text=True, timeout=300)
    assert r2.returncode == 0, (
        'a COMMON block and a procedure of one name did not compile:\n'
        + r2.stderr[-1500:])
