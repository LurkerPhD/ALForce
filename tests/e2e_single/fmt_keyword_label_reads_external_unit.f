C fmt_keyword_label_reads_external_unit.f  —  迁移自
C tests/unit/test_fmt_keyword_label.py (2026-10-11)。
C
C ``FMT = <label>`` 必须把 FORMAT 标签解析成**位置形式解析出的同一个格式**, 而且
C 必须落在**外部单元**上。
C
C 语料: benchmarks/lapack/BLAS/TESTING/sblat2.f 及其 23 个兄弟:
C
C     READ( NIN, FMT = 9984, END = 80 )SNAMET, LTESTT          ! line 276
C     9984 FORMAT( A10, L2 )                                   ! line 431
C
C 生成码曾把**标签号**当成格式实参传下去:
C
C     sblat2.cpp:3267: error: no matching function for call to
C         'read(f2c_i8&, int)'
C
C ``f2c::read`` 没有整数格式的重载(内部单元的 ``f2c::sscanf`` 路径有, 那个会
C 把整数**悄悄吞掉**), 所以只有**外部单元**是响亮地失败 —— 这正是本夹具读写
C 一个**文件单元** (11) 而不是内部单元或 stdin 的原因: e2e 运行时 stdin 是
C 关闭的 (f2c_diff.py passes stdin=DEVNULL), 而程序自己写一条记录再读回来既
C 确定, 又保留"外部单元"这个判据。
C
C 两种拼写各读一遍同一条记录, 值全部打印出来 —— 回归于是是 DIFF(错值)或构建
C 失败(标签没解析), 而不是一句文本断言。
      PROGRAM RWKEYLAB
      CHARACTER*10 SNAMET, NAME2
      LOGICAL LTEST, LTEST2
      INTEGER N, N2
      N = 42
      OPEN(UNIT=11, FILE='rwkeylab.dat', STATUS='UNKNOWN')
      WRITE(11, 9985) N
      WRITE(11, 9986) 'HELLO     ', .TRUE.
      REWIND(11)
C     关键字拼写
      READ(11, FMT = 9985) N
      READ(11, FMT = 9986) SNAMET, LTEST
      WRITE(*, 9987) N, SNAMET(1:5), LTEST
      REWIND(11)
C     位置拼写 —— 与上面同一条记录, 必须得到同一个值
      READ(11, 9985) N2
      READ(11, 9986) NAME2, LTEST2
      WRITE(*, 9987) N2, NAME2(1:5), LTEST2
      CLOSE(11, STATUS='DELETE')
 9985 FORMAT( I4 )
 9986 FORMAT( A10, L2 )
 9987 FORMAT( 'N=', I4, ' S=', A, ' L=', L1 )
      END
