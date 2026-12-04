C CODEGEN_CHECK
C `EXTERNAL DISNAN` 的调用方必须 include 声明 disnan_ 的那个头。
C
C 语料事实 (LAPACK, dgebal/dgeev 家族 + R26 的 280 条): SRC/disnan.f 定义了
C **顶层外部** DISNAN, SRC/la_xisnan.F90 的 MODULE LA_XISNAN 里有一个**模块
C 子程序** DISNAN。dgebal.f 写 `EXTERNAL DISNAN` (**没有** USE) -> 要的是
C disnan_, 但 include 解析到了 la_xisnan.h (只声明
C __la_xisnan_MOD_disnan) —— 调用的符号与声明的符号是两个名字:
C   error: 'disnan_' was not declared in this scope
C
C 能判「哪个 TU 拿了什么」的判据, 在这里是**计数**:
C   * disnan.h 恰好被两个 TU include (定义它的 disnan.cpp + 调用它的
C     caller.cpp); include 决策错成模块头时, caller.cpp 不再 include 它,
C     计数变 1;
C   * la_xisnan.h 恰好被一个 TU include (定义它的 la_xisnan.cpp);
C     caller 张冠李戴时变 2。
C `--multi` 把所有 .cpp/.h 拼成一份文本, 所以「某个 TU 的 include 列表里
C 没有 la_xisnan.h」这种 NOT 会**命中模块自己**(它本来就 include 自己)。
C CHECK: COUNT 2 #include "disnan.h"
C CHECK: COUNT 1 #include "la_xisnan.h"
C CHECK: HAS t = f2c::abi_call(F2C_ABI_PROC(disnan), a(1));
      SUBROUTINE CALLER( N, A )
      INTEGER            N
      DOUBLE PRECISION   A( N )
      LOGICAL            DISNAN, T
      EXTERNAL           DISNAN
      T = DISNAN( A( 1 ) )
      END
