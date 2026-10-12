! gap_local_char_param_concat_undeclared_2 — 同上差距的**纯字面量**拼接变体
!
! 判别意图: 主案例 `gap_local_char_param_concat_undeclared` 的初始化式里含
! 一个**具名**局部参数(`specials = specials_no_slash//achar(47)`)。一个只
! "先把具名常量内联、再拼"的代理修法可以在主案例上通过，却仍然处理不了
! **全部操作数都是字面量**的拼接 —— 本变体正是这种形态，且它是语料里真实
! 存在的兄弟：`jf_test_53.F90` / `jf_test_52.F90` / `jf_test_42.F90` 的内部
! 过程里都有
!
!     character(kind=CK,len=*),parameter :: str = CK_'{'//&
!                                                 CK_'  "a": 1,'//&
!                                                 ... //CK_'}'
!
!   纯字面量拼接(无具名引用)，同样折叠不出常量、同样不产声明、同样在使用点
!   悬空：
!     error: 'str' was not declared in this scope        (jf_test_53/52/42)
!   这三条与 `jf_test_08.F90` 的 `str`/`str2`/`str_invalid`(含具名 `newline`)
!   合起来，正是本差距在测试文件一侧的全部实例。
!
! 判别轴: 操作数全是字面量(带续行的多段拼接)，无任何具名常量参与。
!   对照：单段字面量(`parameter :: p = 'abc'`)正常物化。
!
! 溯源: benchmark/016-json-fortran/json-fortran/test/jf_test_53.F90:29(以及
!   jf_test_52.F90:48、jf_test_42.F90:25)的内部过程 `test_53` / `test_52` /
!   `test_42` 内的局部 PARAMETER。
!
! Fortran:  PASS (gfortran 编译并运行, 打印自检结果, exit 0)
! alforce:  FAIL (BUILD_FAIL —— 'str' was not declared in this scope)

module gap_local_char_param_literal_concat_mod
  implicit none
contains

  subroutine expect_literal(out)
    character(len=*), intent(out) :: out
    ! 纯字面量拼接：全部操作数都是字面量，无一具名常量
    character(len=*), parameter :: str = '{'// &
                                         '  "a": 1,'// &
                                         '  "b": 2,'// &
                                         '  "c": 3'// &
                                         '}'
    out = str
  end subroutine expect_literal

end module gap_local_char_param_literal_concat_mod

program gap_local_char_param_concat_undeclared_2
  use gap_local_char_param_literal_concat_mod
  implicit none
  character(len=40) :: s

  call expect_literal(s)
  if (trim(s) == '{  "a": 1,  "b": 2,  "c": 3}') then
    write(*,'(A)') 'gap_local_char_param_concat_undeclared_2: PASS'
  else
    write(*,'(A,A)') 'gap_local_char_param_concat_undeclared_2: FAIL s=', trim(s)
    call exit(1)
  end if
end program gap_local_char_param_concat_undeclared_2
