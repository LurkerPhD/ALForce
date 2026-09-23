C 单独编译单元 —— 正是这一点让 -fwrapv 变得必需。
C
C  真实语料里 xsort2 的排序比较在**另一个 TU**,跨编译单元无法内联;
C  gcc 在 -O3 下因此把 `a - b < 0` 改写成 `a < b`(只有在有符号溢出是 UB
C  时才等价)。同文件内(见 e2e_single/gap_arith_if_overflow.f)会被内联,
C  改写不发生 —— 那个用例**覆盖不到**它要防的场景,本目录补上。
      SUBROUTINE SORTCMP(Y, R)
      INTEGER Y(2), R
      IF (Y(1) - Y(2)) 100, 200, 300
  100 R = -1
      RETURN
  200 R = 0
      RETURN
  300 R = 1
      END
