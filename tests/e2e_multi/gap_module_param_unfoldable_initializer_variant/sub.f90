! gap_module_param_unfoldable_initializer_variant — sub.f90 (跨文件消费方)
!
! 见 mod.f90 的完整分析。本文件把同一个模块的两个**折不断常量**用在
! 真实位置, 必须把值**内联**进本翻译单元:
!   1. 声明束缚: character(len=max_numeric_str_len) :: str;
!   2. 表达式实参: repeat(space, max_numeric_str_len);
!   3. 纯值读取: 打印/比较 real_exponent_digits。
!
! 本文件与 mod.f90 的 show_params 一起构成判别: 二者读同一个常量, 值必须一致。
! Fortran: PASS(4 配置)。alforce(修好前): FAIL。
subroutine consume_unfoldable_params()
  use unfoldable_params
  implicit none

  character(len=max_numeric_str_len) :: str
  character(len=max_numeric_str_len) :: istr
  integer :: error_cnt

  ! 读模块**自己定义**的那些常量(host association 之外的另一条路: 模块的
  ! CONTAINS 子例程)。它印出的值必须与下面内联的值一致。
  call show_params()

  error_cnt = 0

  str  = repeat(' ', max_numeric_str_len)
  istr = repeat('x', max_numeric_str_len)

  print '(A,I0)', 'use  real_precision       =', real_precision
  print '(A,I0)', 'use  real_exponent_digits =', real_exponent_digits
  print '(A,I0)', 'use  max_numeric_str_len  =', max_numeric_str_len
  print '(A,I0)', 'use  len(str)             =', len(str)

  if (real_precision /= precision(1.0) + 2) then
    print '(A)', 'FAIL: use real_precision'
    error_cnt = error_cnt + 1
  end if
  if (real_exponent_digits /= floor(1.0 + log10(real(max(maxexp, abs(minexp)))))) then
    print '(A)', 'FAIL: use real_exponent_digits'
    error_cnt = error_cnt + 1
  end if
  if (max_numeric_str_len /= real_precision + real_exponent_digits + 6) then
    print '(A)', 'FAIL: use max_numeric_str_len value'
    error_cnt = error_cnt + 1
  end if
  if (len(str) /= max_numeric_str_len .or. len(istr) /= max_numeric_str_len) then
    print '(A)', 'FAIL: use declaration-bound len()'
    error_cnt = error_cnt + 1
  end if
  if (len_trim(str) /= 0) then
    print '(A)', 'FAIL: use str should be all blanks'
    error_cnt = error_cnt + 1
  end if

  print '(A,I0)', 'use  error_cnt=', error_cnt
  if (error_cnt == 0) print '(A)', 'use  PASS'

end subroutine consume_unfoldable_params
