C gap_hollerith_real_space_pad.f — Hollerith 常量不足 4 字符赋给 REAL 变量时,
C 剩余字节应为空格填充(0x20), 而非 NUL(0x00)
C
C 来源: benchmarks/NASTRAN-95/source/mis/tabprt.f
C   LOGICAL DEC
C   REAL    SP(3)
C   DATA    BLANK, TABL, EBB / 1H , 4HTABL, 1HE /
C   ...
C   DO 10 I = 1,96
C 10 HEAD2(I) = BLANK
C   HEAD2(1) = TABL
C   HEAD2(2) = EBB
C   (TABPRT 打印表格标题行 "TABLE   OQG1X":  EBB="E" 后应跟 3 个空格,
C   BLANK=" " 后应跟 3 个空格, 把 HEAD2 整行填充成空格)
C
C 生产周期: tabprt (mis)  失败: DIFF (T01-23-1A)
C   TABPRT 表格标题/整行填充变成 NUL(0x00) 字节, 而非空格 → 输出行错位
C
C 根因(已确认): src/runtime/common.h 的 hollerith<T> 有两个特化:
C   - 整数特化(integral) 用 0x20 空格填充剩余字节(正确, 符合 Fortran 惯例)
C   - 浮点特化(floating_point) 用 T{0} 零初始化再 memcpy, 剩余字节为 NUL(0x00)
C   Fortran 的 Hollerith 常量(1H / 1HE / 2HD 等不足 4 字符)赋给 REAL 变量时,
C   gfortran/ifort 一律用空格填充剩余字节。alforce 生成
C   f2c::hollerith<f2c_real>("E") → 字节 "E\0\0\0", 与 Fortran 的 "E   " 不一致,
C   A4 输出即产生 NUL 字节 → DIFF。
C
C Fortran: 通过 (输出 "E   " / "D   ")
C alforce: 失败 (DIFF, 输出 NUL 字节 "E\0\0\0" / "D \0\0")
      PROGRAM GAP_HOLLERITH_REAL_SPACE_PAD
      REAL EBB, D
      DATA EBB / 1HE /, D / 2HD  /
      WRITE (*,'(A4)') EBB
      WRITE (*,'(A4)') D
      WRITE (*,*) 'DONE'
      END
