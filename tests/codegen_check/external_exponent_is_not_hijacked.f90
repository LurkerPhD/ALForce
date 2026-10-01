C CODEGEN_CHECK
C 反向红线: 用户自己的 exponent 过程不能被当成内建吃掉。
C
C `EXTERNAL :: exponent` 说明那是**用户过程**。修 EXPONENT 那条时最容易犯的
C 错, 就是无条件把任何名为 exponent 的调用内联成运行期内建 —— 那样这个
C 用户子程序就永远调不到了, 而且是静默的(编得过, 结果不对)。
C
C 正向那条(EXPONENT 作为内建被内联)在 exponent_intrinsic_is_a_builtin.f;
C 两条必须同时成立, 所以它们分属两个文件: 断言是**文件级**的。
C
C 正反成对: 只有负向断言时, 一个把调用整个删掉的发射器也能通过。
C CHECK: NOT f2c::exponent
C CHECK: HAS F2C_ABI_PROC(exponent)
      SUBROUTINE M( X, Y )
      IMPLICIT NONE
      REAL :: X, Y
      EXTERNAL :: exponent
      CALL EXPONENT( X, Y )
      END
