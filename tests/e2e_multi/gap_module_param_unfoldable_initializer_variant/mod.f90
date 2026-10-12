! gap_module_param_unfoldable_initializer_variant — mod.f90
!
! 与 base 案例同源的折不断模块常量, 但**两种读法都出现**:
!   1. 模块自己的 CONTAINS 子例程 show_params 读它的**定义**;
!   2. 独立的翻译单元 sub.f90 经 USE 导入, 必须**内联**它的**值**。
!
! 本变体专门否掉一类代理修法: "只让消费方不再发裸名"。
!   base 案例的消费方只做内联, 所以模块自身那条 `= {}`(值为 0)的对象
!   永远不会被读到 —— 代理修法因此能通过 base 案例;
!   而本案例的 show_params 读的正是那条定义, 会印出 0(应为 3/17)。
! 判别轴 = **同一个具名常量的两种读法必须一致**。权威修法(声明即常量的值,
! 两个作用域共用同一条"折不出来就把声明表达式降下来"的规则)使二者一致;
! 只修消费方的代理修法使二者分裂。自检用模块名/编译器查询重算期望值,
! 不钉字面量, 因此 i4/i8 两种宽度与两种编译器下都成立。
module unfoldable_params
  implicit none
  private
  public :: rp_safety_factor, rp_addl_safety, real_precision, &
            maxexp, minexp, real_exponent_digits, &
            max_numeric_str_len, max_integer_str_len, show_params

  ! ── 1) 全由**值**折叠出来的一支(对照, 本来就正确) ──────────────────
  integer, parameter :: rp_safety_factor = 1
  integer, parameter :: rp_addl_safety   = 2
  integer, parameter :: real_precision = rp_safety_factor*precision(1.0) + rp_addl_safety

  ! ── 2) 折不断的调用链: log10 的实参是另一个查询的结果 ──────────────
  integer, parameter :: maxexp = maxexponent(1.0)
  integer, parameter :: minexp = minexponent(1.0)
  integer, parameter :: real_exponent_digits = floor(1.0 + log10( &
                            real(max(maxexp, abs(minexp)))))

  ! ── 3) **纯算式链**: 本式无调用, 折不断只因操作数折不断 ─────────────
  integer, parameter :: max_numeric_str_len = real_precision + real_exponent_digits + 6

  ! ── 4) 对照: 纯字面量 ──────────────────────────────────────────────
  integer, parameter :: max_integer_str_len = 256

contains

  ! 读模块**自己定义**的那两个常量(host association)。自检用编译器查询重算,
  ! 不钉字面量。若模块只发 `= {}`, 这里印出 0 ⇒ error_cnt > 0 ⇒ DIFF。
  subroutine show_params()
    implicit none
    integer :: error_cnt

    error_cnt = 0
    print '(A,I0)', 'self real_precision       =', real_precision
    print '(A,I0)', 'self maxexp               =', maxexp
    print '(A,I0)', 'self minexp               =', minexp
    print '(A,I0)', 'self real_exponent_digits =', real_exponent_digits
    print '(A,I0)', 'self max_numeric_str_len  =', max_numeric_str_len
    print '(A,I0)', 'self max_integer_str_len  =', max_integer_str_len

    if (real_precision /= precision(1.0) + 2) then
      print '(A)', 'FAIL: self real_precision'
      error_cnt = error_cnt + 1
    end if
    if (maxexp /= maxexponent(1.0) .or. minexp /= minexponent(1.0)) then
      print '(A)', 'FAIL: self maxexp/minexp'
      error_cnt = error_cnt + 1
    end if
    if (real_exponent_digits /= floor(1.0 + log10(real(max(maxexp, abs(minexp)))))) then
      print '(A)', 'FAIL: self real_exponent_digits'
      error_cnt = error_cnt + 1
    end if
    if (max_numeric_str_len /= real_precision + real_exponent_digits + 6) then
      print '(A)', 'FAIL: self max_numeric_str_len'
      error_cnt = error_cnt + 1
    end if
    if (max_integer_str_len /= 256) then
      print '(A)', 'FAIL: self max_integer_str_len (literal-valued control)'
      error_cnt = error_cnt + 1
    end if

    print '(A,I0)', 'self error_cnt=', error_cnt
    if (error_cnt == 0) print '(A)', 'self PASS'

  end subroutine show_params

end module unfoldable_params
