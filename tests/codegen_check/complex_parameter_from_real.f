C CODEGEN_CHECK
C 由 REAL 初始化的 COMPLEX PARAMETER 必须保留实部、虚部为 0。
C
C CHALF = RHALF 是"用实数常量初始化复数常量"(Fortran 允许, 虚部为 0)。
C 若折叠时把实部当虚部、或把复数常量降成实数, 值会错但不报错。
C
C 断言直接钉**折出来的常量**: 这是比运行输出更强的判据 —— 输出只是把同样这些
C 常量打印一遍, 而字面量精确到小数点后一位。
C
C kind 用**显式字面量**(WP = 4)而不是 KIND(1.E0): i8 构建额外带 --real8,
C 于是 KIND(1.E0) 在那里是 8, 类型名会从 f2c_c8 漂到 f2c_c16 —— 形态断言写成
C 与宽度无关的形式才在四个配置下同义。(KIND() 折叠另由
C gap_local_parameter_value_in_symbol_table 负责。)
C
C 反向那条钉"实部虚部不许颠倒": 把 REAL 值放进虚部会得到 {0.0, 0.5}。
C CHECK: HAS chalf = f2c_c8{0.5, 0.0}
C CHECK: HAS czero = f2c_c8{0.0, 0.0}
C CHECK: HAS cone = f2c_c8{1.0, 0.0}
C CHECK: HAS ctwo = f2c_c8{2.5, 0.0}
C CHECK: NOT f2c_c8{0.0, 0.5}
      PROGRAM TCPARAM
      IMPLICIT NONE
      INTEGER, PARAMETER :: WP = 4
      COMPLEX(WP), PARAMETER :: CZERO = 0.0_WP
      COMPLEX(WP), PARAMETER :: CONE  = 1.0_WP
      REAL(WP), PARAMETER :: RHALF = 0.5_WP
      COMPLEX(WP), PARAMETER :: CHALF = RHALF
      COMPLEX(WP), PARAMETER :: CTWO  = 2.5_WP
      PRINT *, 'CZERO ', CZERO
      PRINT *, 'CONE  ', CONE
      PRINT *, 'CHALF ', CHALF
      PRINT *, 'CTWO  ', CTWO
      PRINT *, 'R(C)  ', REAL(CONE), AIMAG(CONE)
      PRINT *, 'R(CH) ', REAL(CHALF), AIMAG(CHALF)
      IF (CZERO .EQ. CHALF) PRINT *, 'BAD COMPARE'
      END
