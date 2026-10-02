! `REAL(x)` 必须转成**操作数的默认 kind**(含宽度): `REAL(DOUBLE)` 作为 CALL 实参时
! 宽度就是 ABI —— 被调方按 4 字节读 8 字节的前半, 会印出 0.0000 而 gfortran 印 1.5000。
! 编得过、只有值错, 所以判据是跑出来对拍。
      PROGRAM NARROW
      DOUBLE PRECISION D
      REAL R
      D = 3.0D0 / 2.0D0
      R = REAL( D )
      CALL SUBR( REAL( D ) )
      WRITE(*,'(F12.4)') R
      END

      SUBROUTINE SUBR( A )
      REAL A
      WRITE(*,'(F12.4)') A
      END
