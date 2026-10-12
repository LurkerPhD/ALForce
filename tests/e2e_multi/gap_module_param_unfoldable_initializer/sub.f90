! gap_module_param_unfoldable_initializer — sub.f90 (消费方, 独立翻译单元)
!
! 见 mod.f90 的完整分析。本文件把该模块的**折不断常量**用在三种真实位置:
!   1. 声明束缚: `character(len=max_numeric_str_len) :: str`  —— 语料里
!      json_value_module.F90:12112 `character(kind=CK,len=max_numeric_str_len) :: istr`
!   2. 表达式实参: `repeat(space, max_numeric_str_len)`  —— 语料里 :11844/:9390
!   3. 纯值读取: 打印/比较 real_exponent_digits
!
! 具名常量没有链接符号, 所以这三处**都必须把折叠值内联进本单元**; 折叠失败时
! alforce 发出裸标识符(undecalred)。自检用模块名而非字面量重算期望值, 因此
! i4/i8 两种宽度下都成立且与编译器无关。
!
! Fortran: PASS (4 配置)
! alforce: FAIL (BUILD_FAIL — 'real_exponent_digits' / 'max_numeric_str_len'
!          were not declared in this scope)
subroutine consume_unfoldable_params()
  use unfoldable_params
  implicit none

  character(len=max_numeric_str_len) :: str
  character(len=max_numeric_str_len) :: istr
  integer :: error_cnt

  error_cnt = 0

  str  = repeat(' ', max_numeric_str_len)
  istr = repeat('x', max_numeric_str_len)

  print '(A,I0)', 'real_precision        =', real_precision
  print '(A,I0)', 'maxexp                =', maxexp
  print '(A,I0)', 'minexp                =', minexp
  print '(A,I0)', 'real_exponent_digits  =', real_exponent_digits
  print '(A,I0)', 'max_numeric_str_len   =', max_numeric_str_len
  print '(A,I0)', 'max_integer_str_len   =', max_integer_str_len
  print '(A,I0)', 'len(str)              =', len(str)

  ! 模块的导出面必须仍被正确转译 —— 用消费方自己的查询重算, 不钉字面量。
  if (real_precision /= precision(1.0) + 2) then
    print '(A)', 'FAIL: real_precision'
    error_cnt = error_cnt + 1
  end if
  if (maxexp /= maxexponent(1.0) .or. minexp /= minexponent(1.0)) then
    print '(A)', 'FAIL: maxexp/minexp'
    error_cnt = error_cnt + 1
  end if
  if (real_exponent_digits /= floor(1.0 + log10(real(max(maxexp, abs(minexp)))))) then
    print '(A)', 'FAIL: real_exponent_digits'
    error_cnt = error_cnt + 1
  end if
  if (max_numeric_str_len /= real_precision + real_exponent_digits + 6) then
    print '(A)', 'FAIL: max_numeric_str_len value'
    error_cnt = error_cnt + 1
  end if
  if (len(str) /= max_numeric_str_len .or. len(istr) /= max_numeric_str_len) then
    print '(A)', 'FAIL: declaration-bound len()'
    error_cnt = error_cnt + 1
  end if
  if (len_trim(str) /= 0) then
    print '(A)', 'FAIL: str should be all blanks'
    error_cnt = error_cnt + 1
  end if
  if (max_integer_str_len /= 256) then
    print '(A)', 'FAIL: max_integer_str_len (literal-valued control)'
    error_cnt = error_cnt + 1
  end if

  print '(A,I0)', 'error_cnt=', error_cnt
  if (error_cnt == 0) print '(A)', 'PASS'

end subroutine consume_unfoldable_params
