C gap_arr_scalar_ne_any.f
C Source: MYSTRAN MITC_INITIALIZE (EMG4) incremental conversion
C 生产周期: ANY(NORMAL /= ZERO) BUILD_FAIL
C Fortran:   通过 (编译并运行)
C deepf2c:   失败 (生成的 C++ 编译失败)
C
C 根因: 数组与标量的 /= 比较 ANY(NORMAL /= 0.0) 被生成为
C       f2c::any(normal != 0.0), 但 runtime array_v2.h 只提供
C       arr<T,N> ==/!= arr<T,N> 的数组-数组重载, 缺少 arr 与
C       标量的 ==/!= 重载 (>, <, >=, <= 均有标量版本),
C       导致 C++ 编译报 no match for operator!=
C 复现方式: 一维数组与标量 /= 比较并用 ANY 包裹, 自检输出分支结果
      PROGRAM MAIN
      IMPLICIT NONE
      INTEGER I
      REAL*8 NORMAL(3)
      NORMAL(1) = 1.0D0
      NORMAL(2) = 0.0D0
      NORMAL(3) = 0.0D0
      IF (ANY(NORMAL /= 0.0D0)) THEN
        WRITE(*,*) 'ANY-NE-TRUE'
      ELSE
        WRITE(*,*) 'ANY-NE-FALSE'
      ENDIF
      END
