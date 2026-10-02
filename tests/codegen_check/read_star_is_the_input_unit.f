C CODEGEN_CHECK
C `READ(*,*)` 的 `*` 是**单元**，对 READ 来说是 5（stdin），不是 6。
C
C 语料事实: TESTING/EIG/{c,z,d,s}chkdmd.f90 用 `READ(*,*) M` 从 stdin 取值。
C `*` 在两个位置含义不同 (F2018 12.5.6.2): 单元位置的 `*` 对**输入**语句表示
C INPUT_UNIT, 对**输出**语句表示 OUTPUT_UNIT。运行期早就有权威命名
C (`f2c::input_unit = 5` / `output_unit = 6`, io.h:41) —— 只是单元位置的 `*`
C 没去问它。
C
C 这里钉**发射**: READ 的 `*` 必须是 5, WRITE 的仍必须是 6 (反向红线: 一起
C 改成 5 也错)。运行那一半 (真从 stdin 读到值) 留在 unit —— e2e 的判词用
C `stdin=subprocess.DEVNULL` 跑, 喂不了管道输入。
C CHECK: HAS f2c::read(5
C CHECK: HAS f2c::write(6
      PROGRAM STARUNIT
      IMPLICIT NONE
      INTEGER A, B, C
      READ(*,*) A
      READ(5,*) B
      READ(*,*) C
      WRITE(*,*) A, B, C
      END
