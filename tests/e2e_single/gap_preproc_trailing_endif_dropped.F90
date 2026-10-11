! gap_preproc_trailing_endif_dropped.F90
!
! 溯源: benchmark/016-json-fortran/json-fortran/test/jf_test_*.F90
!   (每个 test 文件都以 `#ifndef INTEGRATED_TESTS` 守卫 program 单元,
!    文件最后一行是配对的 `#endif`)
! 失败模式: BUILD_FAIL (整批全 C++ 的 sweep, build_jsonfortran)
!   curr/cpp_candidates/test/jf_test_13.cpp:63: error: unterminated #ifndef
!
! 根因(定位到的最小形态, 不修): 顶层 cpp 指令在解析时被缓冲, 只**附着到它后面的
! 那个单元**(parser.py::_flush_directives)。位于文件末尾、后面再无单元的指令
! 因此永远没有宿主, 被静默丢弃。`#ifndef INTEGRATED_TESTS` 附在 program 单元上
! 被发射, 而文件末尾配对的 `#endif` 没有任何单元可附 -> 消失。生成的 .cpp 于是
! 带一个未闭合的 `#ifndef`, 编译不过。
!
! 判别轴: 指令是否位于**最后一个单元之后**(文件末尾)。把 `#endif` 挪到任何单元
! 之前都能被发射; 只有末尾这一个落点会丢。
!
! Fortran:   通过 (gfortran/ifort 按扩展名启用预处理, INTEGRATED_TESTS 未定义,
!            program 分支有效, 打印自检值, exit 0)
! alforce:   失败 (BUILD_FAIL: 生成的 .cpp 为 `unterminated #ifndef`)

#ifndef INTEGRATED_TESTS
program gap_preproc_trailing_endif_dropped
  implicit none
  integer :: n
  n = 5
  if (n /= 5) stop 1
  write(*,'(A,I0)') 'gap_preproc_trailing_endif_dropped: PASS n=', n
end program gap_preproc_trailing_endif_dropped
#endif
