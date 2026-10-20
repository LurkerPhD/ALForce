! CODEGEN_CHECK
! 真正的内建调用不得铸造一个遮蔽它自己实现的变量 (反向红线)。
!
! round 24 里, 对**内建** PRESENT 的调用曾被铸出一个隐式变量
! ``f2c_r4 present_ = {0};``, 遮蔽了运行时的 ``present_()`` —— 36 个
! CPP_BUILD_FAIL。上一条 (statement function) 修的是"被定义的拼写是内建"的
! 那一面; 这一条钉住另一面: 拼写是内建**且确实是内建调用**时, 不得出现变量。
!
! 夹具是**合法**程序 —— ``PRESENT`` 取 OPTIONAL 哑元, `F = PRESENT(1)` 不是
! 合法 Fortran, 会因"根本没被 lower"而空过。
!
! 宽度不钉: i8 配置同时打开 REAL8, 默认 REAL 变 8 字节, 所以负例写成与类型名
! 无关的 `present_ = {0}` 形态。正向那条证明这个单元真的被转换过 (否则负例会
! 空过)。`PRESENT` 对哑元内联成 ABI 槽 _p_<name> 上的谓词调用, 所以正向断言
! 钉的是"运行时 helper 仍被调用, 实参是那个槽", 不是 Fortran 名字本身。
! CHECK: HAS present_(_p_y)
! CHECK: NOT present_ = {0}
      SUBROUTINE SHOW(X, Y)
      INTEGER X, Y
      OPTIONAL Y
      LOGICAL F
      F = PRESENT(Y)
      PRINT *, F, X
      END
