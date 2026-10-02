! CONTAINS 子程序**后面**的 #endif 必须到达宿主。
!
! TAKE_THE_ELSE 刻意不定义, 于是走 #else 分支 —— 带着 CONTAINS 子程序的那一支,
! 而紧跟该子程序之后的 #endif 正是被丢掉的语句。丢了它, 宿主的收尾花括号
! 落进 #else 里, 链未终止 (且会把下一个函数一起吞掉)。
!
! 判据是两半: 文件能编过 (响的那一半), 且印出的值与 gfortran 相同 —— 只把
! #endif 挪到无害处的"修法"仍须给出正确的数。
!
! 用**大写**扩展名 .F90: 参考侧 gfortran 与 CMake 都按扩展名启用预处理
! (实测 .f90 会报 "Illegal preprocessor directive", .F90 正常)。
      PROGRAM PPENDIF
      REAL R
      EXTERNAL WRAP
      R = WRAP( 3.0 )
      WRITE(*,'(F12.4)') R
      END

      REAL FUNCTION WRAP( X )
      REAL X
#ifdef USE_IEEE_INTRINSIC
      WRAP = X * 100.0
#elif USE_ISNAN
      WRAP = X * 10.0
#else
      WRAP = INNER( X )

      CONTAINS
      REAL FUNCTION INNER( Y )
      REAL Y
      INNER = Y + 0.5
      END FUNCTION INNER
#endif
      END FUNCTION WRAP
