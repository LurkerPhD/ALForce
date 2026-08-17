! gap_module_private_extern_static — native Fortran 入口，自检输出（调用两次
! 验证 SAVE/static 语义）。
program gap_priv_main
  implicit none
  call gap_sub
  call gap_sub
end program gap_priv_main
