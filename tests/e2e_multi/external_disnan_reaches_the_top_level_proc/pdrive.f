C 驱动: 调用 CALLER, 使上面那条判据既编译又运行。
      PROGRAM PDRIVE
      DOUBLE PRECISION A( 1 )
      A( 1 ) = 1.0D0
      CALL CALLER( 1, A )
      END
