C REAL 与 COMPLEX 的比较必须两个方向都可用。
C
C 语料: benchmarks/lapack/SRC/clahqr.f:345 的 IF( TST.EQ.ZERO ),
C TST 是 REAL, ZERO 是 PARAMETER 的 COMPLEX。修前 clahqr.cpp:145 报
C   ambiguous overload for 'operator=='
C     (operand types are 'f2c_r4' {aka 'float'} and 'f2c_c8')
C 因为算术运算符有「标量在左」的镜像, 比较运算符没有。
C
C Fortran 规定 REAL == COMPLEX 合法 (F2018 10.1.5.2.2: 数值类型按表提升,
C REAL 提升为虚部为零的 COMPLEX)。
      PROGRAM CMPPROG
      REAL TST
      TST = 0.0E0
      CALL CMP( TST )
      WRITE( 6, '(A,F8.4)' ) ' zero: ', TST
      TST = 2.5E0
      CALL CMP( TST )
      WRITE( 6, '(A,F8.4)' ) ' nonzero: ', TST
      END

      SUBROUTINE CMP( TST )
      COMPLEX            ZERO
      REAL               TST
      PARAMETER          ( ZERO = ( 0.0e0, 0.0e0 ) )
      IF( TST.EQ.ZERO ) THEN
         TST = 1.0e0
      END IF
      END
