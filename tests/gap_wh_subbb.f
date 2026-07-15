C gap_wh_subbb.f — Source: benchmarks/NASTRAN-95/source/mis/subbb.f
C Prod cycle: subbb  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C deepf2c:   FAIL — no unary operator+(common_ref<f2c_complex>)
C
C Root cause: generator.py _expr_str() emits (+ai) for Fortran's
C explicit unary + on COMMON block COMPLEX variables (line 16636:
C return f"({op}{operand})").  The runtime defines unary
C operator-(f2c_complex) but no corresponding operator+(f2c_complex),
C so (+common_ref<f2c_complex>) fails to compile.
      PROGRAM GAP_WH_SUBBB
      COMPLEX A, B
      COMMON /BLK/ A, B
      A = (1.0, 2.0)
      B = (+A)
      WRITE(*,*) 'PASS: ', B
      END
