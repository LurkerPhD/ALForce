"""同名单元的作用域必须按**单元实例**分开，不能按名字合并。

### 语料事实（edd 门禁 TEST 5：BLAS `_64` 的 error-exit 测试全灭）

`benchmarks/lapack` 里有 **14 个 `SUBROUTINE XERBLA`**，其中两个的
`/SRNAMC/` 成员长度不同：

```
TESTING/EIG/xerbla.f:90     CHARACTER*32       SRNAMT
BLAS/TESTING/sblat2.f:3413  CHARACTER*10       SRNAMT
```

整目录转换后 `sblat2.cpp` 的 `xerbla` 拿到了 **32**：

```cpp
void xerbla(...) {  f2c::common_ref<f2c::fstring<32>> srnamt = {};   // 错，应 10
void MAIN__()   {  f2c::common_ref<f2c::fstring<10>> srnamt = {};   // 对
```

`fstring<32>` 按 32 字符读那块 10 字节的 COMMON，其后的内存是 NUL 而非空格
→ `LEN_TRIM(SRNAMT) = 32` → `SRLEN = MIN(LEN_TRIM(SRNAME), 32)`。

`XERBLA` 用它做名字比对（`sblat2.f:3431`）：

```fortran
      SRLEN = MIN(LEN_TRIM(SRNAME), LEN_TRIM(SRNAMT))
      IF( SRNAME(1:SRLEN).NE.SRNAMT(1:SRLEN) )THEN
```

* `_64`（ILP64）变体：`SRNAME = 'SGEMV_64 '` → `LEN_TRIM = 8` →
  `SRLEN = MIN(8, 32) = 8` → 比 `'SGEMV_64'` vs `'SGEMV   '` → **不等，每个
  error-exit 用例都失败**（`sblat2_64.out` 里 `6 RUN, 6 FAILED`）。
* 非 64 变体：`SRNAME = 'SGEMV '` → `LEN_TRIM = 5` →
  `SRLEN = MIN(5, 32) = 5` → 比前 5 个字符**相等** —— 侥幸躲过，
  这就是为什么只有 `_64` 暴露。

### 根因

`ScopedSymbolTable._unit_scope` **按单元名索引**
（`symbol_collector._scope_name_for` 只返回小写单元名），而 `enter_scope`
**故意**让同名单元共用一个 dict（注释说是为了不丢 MYSTRAN 那三个 CONTAINS
`GET_MAX_MIN_ABS` 的声明）。

于是转 BLAS 的 `XERBLA` 时 `lookup_current('srnamt')` 命中的可能是 EIG 那个
`CHARACTER*32`。**单文件**转是对的，**整目录**转才错 —— 与 R75/R59 同根：
按名字键控，而不是按单元本身。

本文件断言：两个同名 `XERBLA` 各自保留自己的 `/SRNAMC/` 成员长度。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# 两个同名单元，同一个 COMMON 块名，成员长度不同。
_EIG = """\
      SUBROUTINE XERBLA( SRNAME, INFO )
      IMPLICIT NONE
      INTEGER            INFO
      CHARACTER*(*)      SRNAME
      CHARACTER*32       SRNAMT
      COMMON             /SRNAMC/SRNAMT
      SRNAMT = 'EIG32'
      RETURN
      END
"""

_BLAS = """\
      SUBROUTINE XERBLA( SRNAME, INFO )
      IMPLICIT NONE
      INTEGER            INFO
      CHARACTER*(*)      SRNAME
      CHARACTER*10       SRNAMT
      COMMON             /SRNAMC/SRNAMT
      SRNAMT = 'BLAS10'
      RETURN
      END
"""


def _convert_two(tmp_path: Path):
    src = tmp_path / "src"
    (src / "eig").mkdir(parents=True)
    (src / "blas").mkdir(parents=True)
    (src / "eig" / "xerbla.f").write_text(_EIG)
    (src / "blas" / "xerbla.f").write_text(_BLAS)
    out = tmp_path / "out"
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
         str(src), "-o", str(out)],
        capture_output=True, text=True, timeout=1800)
    assert r.returncode == 0, (r.stdout or "")[-1500:] + (r.stderr or "")[-800:]
    got = {}
    for tag, want in (("eig", 32), ("blas", 10)):
        cpp = out / tag / "xerbla.cpp"
        assert cpp.exists(), f"{tag}/xerbla.cpp 没生成"
        got[tag] = cpp.read_text()
    return got


def test_each_same_named_unit_keeps_its_own_common_member_length(tmp_path):
    """红线：两个同名 `XERBLA` 各自用自己的 `/SRNAMC/` 成员长度。

    按名字合并作用域时，`blas/xerbla.cpp` 会拿到 `eig` 那个的
    `fstring<32>` —— 于是 `LEN_TRIM(SRNAMT)` 变成 32，`SRLEN` 被撑大，
    XERBLA 的名字比对失败（BLAS `_64` 的 error-exit 全灭）。
    """
    got = _convert_two(tmp_path)
    assert "f2c::fstring<32>" in got["eig"], (
        "eig/xerbla 的 CHARACTER*32 没生成 fstring<32>：\n" + got["eig"][:2000])
    assert "f2c::fstring<10>" in got["blas"], (
        "blas/xerbla 拿到了**别的单元**的 /SRNAMC/ 长度（应为 fstring<10>）"
        "—— 作用域按单元名合并了：\n" + got["blas"][:2000])


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
