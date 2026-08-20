C gap_array_scalar_strided_section.f
C Source: NASTRAN-95 incremental conversion (array section subscript list)
C 生产周期: array section subscript list 失败: E030 (Lowering failed) / DIFF
C Fortran:   通过 (编译并运行)
C deepf2c:   失败 (转换报错或生成错误的下标)
C
C 根因: _parse_expression_list 解析逗号分隔的 section 下标时, 若 exprs[-1]
C       已是闭合的 range ([2,8]), 再遇到 ':' 旧代码把它当作 lo 重新开
C       range, 得到嵌套结构 [[2,8],None] 而非 [2,8],[None,None], 导致
C       "arr(1, 2:8, :)" 的第三维丢失 (生成 slice({1,1},{1,9}),
C       arr(1, 2:8:2) 则直接 E030 转换失败)。
C       修复: 当 prev 已是闭合 range 时, 该 ':' 要么是 stride (追加到原
C       range: G(1:3:2) -> [1,3,2]), 要么是新 section 的起点 (lo=None:
C       G(1:3, :) -> [1,3],[None,None]), 不能再 rebind 已闭合 range 的 lo。
C 复现方式: 三维数组 arr(i,j,k)=i+j*10+k*100, 取 arr(1, 2:8, :)
C       -> j = 2..8, k = 1..9, i = 1
C       Fortran 输出从 121 (k=1,j=2) 开始; deepf2c 旧代码输出 111..191
C       (把 j 维丢失, 当成了 i 维 1..9)
      PROGRAM MAIN
      IMPLICIT NONE
      INTEGER ARR(9, 9, 9)
      INTEGER I, J, K
      DO K = 1, 9
        DO J = 1, 9
          DO I = 1, 9
            ARR(I, J, K) = I + J * 10 + K * 100
          END DO
        END DO
      END DO
      WRITE(*,*) ARR(1, 2:8, :)
      END
