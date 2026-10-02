! CHARACTER 的 `SELECT CASE` 不许发射 C++ `switch`(要求整型控制表达式, 编不过)。
!
! 语料: NASTRAN-95 mds/nastran.f90 用它解析命令行 (trim(theArg))。lowering 本来
! 就会发 if-else 链(开区间选择子 `(: H)` 就这么走), 但分派只问了"是不是开区间",
! 于是 CHARACTER 非区间选择子走了 switch 分支 → `switch quantity not an integer`。
!
! 判据: 程序编得过且印出正确分支('-o' -> output)。
program p
  implicit none
  character(len=80) :: thearg
  thearg = '-o'
  select case (trim(thearg))
  case ('-o')
     print *, 'output'
  case ('-l')
     print *, 'log'
  case default
     print *, 'other'
  end select
end program p
