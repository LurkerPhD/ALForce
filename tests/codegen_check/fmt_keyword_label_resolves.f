C CODEGEN_CHECK
C CHECK: COUNT 2 f2c::read(nin, "(A10,L2)")
C CHECK: COUNT 2 f2c::sscanf(line, "(A10,L2)")
C CHECK: COUNT 2 f2c::sprintf(line, "('N=',I4)")
C CHECK: NOT f2c::read(nin, 9984)
C CHECK: NOT f2c::sprintf(line, 9985)
C
C ``FMT = <label>`` 必须把 FORMAT 标签解析成位置形式解析出的**同一个格式**.
C
C 语料: benchmarks/lapack/BLAS/TESTING/sblat2.f 及其 23 个兄弟, 用的正是关键字
C 形式:
C
C     READ( NIN, FMT = 9984, END = 80 )SNAMET, LTESTT          ! line 276
C     9984 FORMAT( A10, L2 )                                   ! line 431
C
C 生成码曾把**标签号**当成格式实参传下去:
C
C     sblat2.cpp:3267: error: no matching function for call to
C         'read(f2c_i8&, int)'
C       auto _f2c_r = f2c::read(nin, 9984);
C
C —— 语料里 15 处 x 2 条诊断.
C
C Fortran 规定括号关键字形式与位置形式是**同一件事**(F2018 12.5.6.2):
C `READ( NIN, 9984 )` 与 `READ( NIN, FMT = 9984 )` 只差拼写, 因为 READ 说明符
C 表的第二个位置**就是**格式. 所以判据写成"两种拼写产出同一个调用": 夹具把每
C 条 `FMT=` 语句紧挨着放一条位置形式的同一语句, 于是 COUNT 2 就是那条语言规则
C 本身, 不是它的近似 ——
C
C   * 标签没解析 -> 行是 `f2c::read(nin, 9984)`, 两条 pattern 都不符 -> 计数 0;
C   * 只有一条路径解析对 -> 计数 1;
C   * 两条都对 -> 计数 2.
C
C `NOT f2c::read(nin, 9984)` 是语料那个编译错误的文本形态:
C `f2c::read` 没有整数格式的重载(内部单元的 `f2c::sscanf` 路径有, 那是
C 关键字形式在外部队上失败的**原因** —— 外部队没有那种重载, 所以语料是响亮
C 地失败而不是悄悄地读进垃圾). 编译那一条由 codegen_check 表达不了(它只比对
C 文本), 由语料自身与 tests/e2e_multi 的构建覆盖.
C
C 引号解码那条(`''` -> `'`)是 tests/codegen_check/fmt_keyword_quote_is_decoded.f,
C 两条 pattern 各自独立: 这里钉标签解析, 那里钉字面量还原.
      PROGRAM RWLAB
      CHARACTER*10 SNAMET
      CHARACTER*20 LINE
      LOGICAL LTEST
      INTEGER NIN, N
      NIN = 5
      N = 42
      READ( NIN, FMT = 9984 )SNAMET
      READ( NIN,       9984 )SNAMET
      READ( LINE, FMT = 9984 )SNAMET, LTEST
      READ( LINE,       9984 )SNAMET, LTEST
      WRITE( LINE, FMT = 9985 )N
      WRITE( LINE,       9985 )N
 9984 FORMAT( A10, L2 )
 9985 FORMAT( 'N=', I4 )
      END
