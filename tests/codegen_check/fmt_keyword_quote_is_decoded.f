C CODEGEN_CHECK
C `FMT=` 的字符字面量必须像位置形式一样还原 Fortran 的双写引号 `''`。
C
C 语料事实（edd 门禁 TEST 5：`ctest`/`dtest`/`stest` 及其 `_64` 共 6 个进程
C 100% CPU 空转，`ctest.out` 里出现乱码 `y^AS12.6,0`）：`alahd.f:154`
C
C     WRITE( IOUNIT, FMT = '( '' Matrix types:'' )' )
C
C 本该打印 ` Matrix types:`，却发射
C
C     f2c::write(iounit, "( '' Matrix types:'' )", f2c::literal);
C
C —— 字面量里的 `''` **从未被还原成单引号**，运行期的格式解析器于是把 `''`
C 读成"空字符串字面量"，把后面的文字当成**格式描述符**逐字符解析，产出乱码。
C 同一个 WRITE 写成位置形式就是对的，因为 `parser.py` 的 `FMT=` 分支只
C `strip("'\"")` 剥外层引号，把 `io_hir.py` 解码逻辑的前提破坏了。
C
C 判据是**两条路径必须产出同一个调用**：夹具把每个 `FMT=` 语句紧挨着放一条
C 位置形式的同一语句，所以「FMT= 与位置形式逐字符相同」就是
C **该调用行恰好出现两次**。COUNT 2 是这条性质本身，不是它的近似：
C
C   * 双写引号没还原 -> 行是 `"( '' Test ratios:'' )"`，与下面的 pattern 不符
C     -> 计数 0（HAS 与 COUNT 1 都拦不住"两次都错成同一个样子"）；
C   * 只有一条路径还原对 -> 计数 1；
C   * 两条都对 -> 计数 2。
C
C 第二条 pattern 钉边界：`''''` 按 Fortran 语义折成**一对**引号
C （`( ' It''s here' )`），不是原样残留（`... It''''s here ...` 会是另一行）。
C
C 这条以前记在 tests/unit/test_io_fmt_specifier_quotes.py，理由写的是
C 「codegen_check 只有 HAS/NOT 没有计数」。计数的 COUNT 谓词已经存在，
C 该理由不再成立 —— 上面两条 pattern 逐条对应原来的 7 条断言。
C CHECK: COUNT 2 f2c::write(iounit, "( ' Test ratios:' )", f2c::literal);
C CHECK: COUNT 2 f2c::write(iounit, "( ' It''s here' )", f2c::literal);
C CHECK: COUNT 4 f2c::write(iounit,
      PROGRAM P
      IMPLICIT NONE
      INTEGER IOUNIT
      IOUNIT = 6
      WRITE( IOUNIT, FMT = '( '' Test ratios:'' )' )
      WRITE( IOUNIT,     '( '' Test ratios:'' )' )
      WRITE( IOUNIT, FMT = '( '' It''''s here'' )' )
      WRITE( IOUNIT,     '( '' It''''s here'' )' )
      END
