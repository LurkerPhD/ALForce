"""R72 红线：语句函数的调用必须用它**自己声明的**类型，不能退回隐式类型。"""
from __future__ import annotations
import subprocess
import sys
from pathlib import Path
ROOT = Path("/home/lurker/deepf2c")

SRC = """\
      SUBROUTINE STMTFUNC( FF, GG, CCC )
      COMPLEX*16         FF, GG
      DOUBLE PRECISION   CCC, CABSMAX, ABSSQ
      CABSMAX( Z ) = MAX( ABS( DBLE( Z ) ), ABS( DIMAG( Z ) ) )
      ABSSQ( Z ) = DBLE( Z )**2 + DIMAG( Z )**2
      CCC = MAX( CABSMAX( FF ), CABSMAX( GG ) )
      RETURN
      END
"""

def _convert(tmp: Path) -> str:
    f = tmp / "sf.f"
    f.write_text(SRC)
    out = tmp / "out"
    r = subprocess.run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
                        str(f), "-o", str(out)],
                       capture_output=True, text=True, timeout=900)
    cpp = list(out.glob("*.cpp"))
    assert cpp, (r.stdout or "")[-1500:] + (r.stderr or "")[-800:]
    return cpp[0].read_text()

def test_statement_function_keeps_its_declared_type(tmp_path):
    text = _convert(tmp_path)
    body = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("//"))
    assert "max_real" not in body, (
        "语句函数 CABSMAX 声明为 DOUBLE PRECISION，却被当成隐式 REAL 用 —— "
        "`MAX(CABSMAX(F),CABSMAX(G))` 会选 max_real 把两个 double 截成 4 字节：\n" + body)
    assert "max_double" in body, body

if __name__ == "__main__":
    raise SystemExit(__import__("pytest").main([__file__, "-q"]))
