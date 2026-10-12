! gap_module_param_unfoldable_initializer_variant — driver (kept in Fortran)
!
! 刻意**不** use 该模块: 被转换的模块在混合构建里不产生 .mod, 所以驱动只走
! sub.f90 的入口(与 base 案例同形)。两种读法都在 consume_unfoldable_params
! 里跑到:
!   * call show_params() —— 模块自己的 CONTAINS 子例程, 读模块**定义**的常量;
!   * 该过程自己经 USE 内联的常量**值**。
! 二者必须都等于 gfortran 折叠出的值, 否则 DIFF。
program gap_driver
  implicit none
  call consume_unfoldable_params()
end program gap_driver
