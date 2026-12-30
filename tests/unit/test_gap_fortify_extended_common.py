"""Reproducer for GCC -O2 -D_FORTIFY_SOURCE=3 SIGABRT on extended COMMON blocks.

In legacy F77 programs (notably NASTRAN-95's ``COMMON /ZZZZZZ/`` open-core
allocator in ``dbmint.f`` / ``dbmmov.f``), the main program declares the full
COMMON block (e.g. ``char zzzzzz_[56000000]``) while helper subroutines declare
a smaller prefix (e.g. ``char zzzzzz_[2800000]`` or ``CORE(1)``) and index
beyond the local TU's declared extent into the linker-merged COMMON storage.

Under Ubuntu GCC ``-O2`` (``-D_FORTIFY_SOURCE=3``), ``std::memcpy`` /
``std::memmove`` / ``std::memset`` / ``std::fread`` are wrapped by glibc's
``__builtin___*_chk(..., __builtin_dynamic_object_size(dst, 0))`` helpers.
When ``alias_store`` / ``_assign_run`` / ``assign_char_buf`` / ``_unf_seq_read``
inline into a TU whose local COMMON symbol is smaller than the merged block,
``__builtin_dynamic_object_size`` reports 0 remaining bytes and aborts with
``SIGABRT`` (``*** buffer overflow detected ***: terminated``).
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_INC = REPO_ROOT / "src" / "alforce"

TU_MAIN = r"""
#include <cstdio>
#include <cstring>
#include "runtime/common.h"

extern "C" {
    alignas(16) F2C_ATTR_COMMON_BA char zext_fortify_[65536];
    alignas(16) F2C_ATTR_COMMON_BA char zchr_fortify_[1024];
    void write_extended_common_(int* idx1, int* idx2, int* n, const char* tmp_path, int* path_len);
}

int main() {
    std::memset(zext_fortify_, 0, sizeof(zext_fortify_));
    std::memset(zchr_fortify_, ' ', sizeof(zchr_fortify_));
    int* words = reinterpret_cast<int*>(zext_fortify_);
    for (int i = 0; i < 16; ++i) words[1000 + i] = 100 + i;

    char tmppath[] = "/tmp/f2c_fortify_unf_XXXXXX";
    int fd = mkstemp(tmppath);
    if (fd < 0) return 10;
    FILE* fp = fdopen(fd, "wb");
    if (!fp) return 11;
    int32_t rec_bytes = 4 * sizeof(int32_t);
    int32_t payload[4] = {701, 702, 703, 704};
    std::fwrite(&rec_bytes, sizeof(rec_bytes), 1, fp);
    std::fwrite(payload, sizeof(int32_t), 4, fp);
    std::fwrite(&rec_bytes, sizeof(rec_bytes), 1, fp);
    std::fclose(fp);

    int i1 = 1001; // 1-based Fortran index -> words[1000] (byte 4000 > TU2's 16-byte decl!)
    int i2 = 2001; // 1-based Fortran index -> words[2000] (byte 8000)
    int n = 16;
    int plen = static_cast<int>(std::strlen(tmppath));
    write_extended_common_(&i1, &i2, &n, tmppath, &plen);
    std::remove(tmppath);

    for (int i = 0; i < 16; ++i) {
        if (words[2000 + i] != 100 + i) {
            std::printf("FAIL move idx=%d got=%d\n", i, words[2000 + i]);
            return 2;
        }
    }
    if (words[3000] != 42 || words[3001] != 43 || words[3002] != 44) {
        std::printf("FAIL scalar got=%d,%d,%d\n", words[3000], words[3001], words[3002]);
        return 3;
    }
    if (words[4000] != 701 || words[4003] != 704) {
        std::printf("FAIL fread got=%d,%d\n", words[4000], words[4003]);
        return 4;
    }
    if (std::memcmp(zchr_fortify_ + 400, "HELLO   ", 8) != 0) {
        std::printf("FAIL char\n");
        return 5;
    }
    std::printf("PASS\n");
    return 0;
}
"""

TU_SUB = r"""
#define F2C_NO_POLY
#define F2C_NO_NAMELIST
#include "runtime/common.h"

extern "C" {
    // Intentionally smaller prefix than TU_MAIN (matches NASTRAN dbmint/dbmmov!)
    alignas(16) F2C_ATTR_COMMON_BA char zext_fortify_[16];
    alignas(16) F2C_ATTR_COMMON_BA char zchr_fortify_[8];

    void write_extended_common_(int* idx1, int* idx2, int* n, const char* tmp_path, int* path_len) {
        f2c::array<f2c_i4, 1, f2c::ext<4, 1>> mem;
        F2C_COMMON(zext_fortify), mem;
        f2c::array<f2c::fstring<8>, 1, f2c::ext<1, 1>> cmem;
        F2C_COMMON(zchr_fortify), cmem;

        // 1. Direct farrs_view / common_ref stores past local TU COMMON extent (dbmint pattern)
        mem(3001) = 42;
        mem(3002) = 43;
        mem(3003) = 44;

        // 2. Indexed loop copy past local TU COMMON extent (dbmmov pattern)
        int i1 = *idx1;
        int i2 = *idx2;
        int cnt = *n;
        for (int i = 1; i <= cnt; ++i) {
            mem(i2 + i - 1) = mem(i1 + i - 1);
        }

        // 3. CHARACTER COMMON element write past local TU extent (assign_char_buf)
        cmem(51) = "HELLO";

        // 4. Unformatted READ directly into extended COMMON slice (_unf_seq_read)
        (void)path_len;
        f2c::fstring<128> fname(tmp_path);
        f2c::open(47).file(fname).form("UNFORMATTED").status("OLD");
        {
            auto r = f2c::read(47).unformatted();
            for (int i = 0; i < 4; ++i) {
                r, mem(4001 + i);
            }
        }
        f2c::close(47);
    }
}
"""


@pytest.mark.parametrize("alias_flag", ["-fno-strict-aliasing", "-fstrict-aliasing"])
def test_fortify_source_extended_common_does_not_abort(alias_flag: str) -> None:
    """Cross-TU extended COMMON writes/reads must pass under -O2 -D_FORTIFY_SOURCE=3."""
    if shutil.which("g++") is None:
        pytest.skip("g++ not available")

    with tempfile.TemporaryDirectory(prefix="f2c_fortify_") as td:
        tdp = Path(td)
        main_cpp = tdp / "main.cpp"
        sub_cpp = tdp / "sub.cpp"
        main_o = tdp / "main.o"
        sub_o = tdp / "sub.o"
        exe = tdp / "test_fortify.exe"

        main_cpp.write_text(TU_MAIN, encoding="utf-8")
        sub_cpp.write_text(TU_SUB, encoding="utf-8")

        base_flags = [
            "g++", "-std=c++17", "-O2", "-D_FORTIFY_SOURCE=3", alias_flag,
            "-DF2C_COMPILER_GFORTRAN", "-DF2C_ABI_GFORTRAN", "-DF2C_FC_GFORTRAN",
            f"-I{RUNTIME_INC}",
        ]
        subprocess.run([*base_flags, "-c", str(main_cpp), "-o", str(main_o)], check=True)
        subprocess.run([*base_flags, "-c", str(sub_cpp), "-o", str(sub_o)], check=True)
        subprocess.run(["g++", str(main_o), str(sub_o), "-o", str(exe)], check=True)

        proc = subprocess.run([str(exe)], capture_output=True, text=True, timeout=15)
        assert proc.returncode == 0, (
            f"aborted rc={proc.returncode} stdout={proc.stdout!r} stderr={proc.stderr!r}"
        )
        assert "PASS" in proc.stdout
