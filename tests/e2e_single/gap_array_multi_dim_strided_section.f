C gap_array_multi_dim_strided_section.f
C Source: NASTRAN-95 incremental conversion (multi-dim array section with stride)
C 生产周期: array section subscript list 失败: DIFF
C Fortran:   通过 (编译并运行)
C alforce:   失败 (C++ 输出与 Fortran 不同 -> DIFF)
C
C 根因: 解析修复后, arr(1, 2:8:2) 正确生成 arr.slice({1, 1}, {2, 8, 2}),
C       但 src/runtime/array_v2.h 的多维 slice() 重载循环只按
C       for (j = s1; j <= e1; ++j) 遍历, 完全忽略 range.step:
C       C++ 输出 21 31 41 51 61 71 81 (7 个元素, j=2..8 全部),
C       Fortran 输出 21 41 61 81 (4 个元素, j=2,4,6,8)。
C       仅 1D slice_stride() 支持 stride; 2D/3D/4D slice() 均未处理 step。
C 复现方式: 二维数组 arr(i,j)=i+j*10, 取 arr(1, 2:8:2) ->
C       j = 2,4,6,8, i = 1 -> 21, 41, 61, 81
      PROGRAM MAIN
      IMPLICIT NONE
      INTEGER ARR(9, 9)
      INTEGER I, J
      DO J = 1, 9
        DO I = 1, 9
          ARR(I, J) = I + J * 10
        END DO
      END DO
      WRITE(*,*) ARR(1, 2:8:2)
      END
