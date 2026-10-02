! 同一函数作用域里两个降级成 if 链的 SELECT, **不许共用**那条链的临时量。
!
! 语料: NASTRAN-95 nastran_cmd_line 把两种形状背靠背放着(整型开区间 + CHARACTER)。
! 链的临时量原是固定名 `_f2c_sw_val`, 而 `_dedup_unit_body` 对同一作用域里重复名
! **只留第一个声明** —— 第二条链的声明被丢, 它的比较跑在第一条链的 `f2c_i4` 上:
!   error: ISO C++ forbids comparison between pointer and integer
! 每个 SELECT 一个唯一名才能各用各的。
!
! 判据: 编得过, 且两条链各自印对分支 (zero / out)。
program p
  implicit none
  integer :: status
  character(len=80) :: thearg
  status = 0
  thearg = '-o'
  select case (status)
  case (1:)
     print *, 'high'
  case (:-1)
     print *, 'low'
  case default
     print *, 'zero'
  end select
  select case (trim(thearg))
  case ('-o')
     print *, 'out'
  case ('-l')
     print *, 'log'
  case default
     print *, 'other'
  end select
end program p
