! gap_select_case_temp_crosses_label_variant — 判别变体 (强化测试, 不修改任何既有案例)
!
! 与主案例 `gap_select_case_temp_crosses_label.f90` 是**同一条**缺陷
! (CASE 体内物化的语句级声明跨过了后面的 case 标签), 但换掉了产生该声明的
! 机制与名字, 用来否证"按实例打特判"的代理修法:
!
!   (a) CASE 1 里放一个**嵌套的 CHARACTER SELECT** —— C++ 的 switch 要求
!       整数控制表达式, 所以它落成 if 链, 并在 case 体内物化
!       `auto _f2c_sw_val_<n>`, 名字与被调函数、结果缓冲区毫无关系。
!       "只给 `_f2c_retbuf_*` 那一处补花括号"的修法在这里必然退回
!       `error: jump to case label` / "crosses initialization of
!       'auto _f2c_sw_val_1'"。
!
!   (b) 同一 CASE 里的 `pair_up` 结果宽度是 `len(a) + 2*len(b)` —— 与主案例的
!       `join2` / `len(a)+len(b)`、与 `gap_char_result_buffer_undeclared` 的
!       `glue` 都不同, 缓冲区名 `_f2c_retbuf_pair_up_0` 也是新的。按被调函数
!       名或按宽度表达式特判的修法在这里失效。
!
!   (c) CASE 2 里放一个**运行时上界**的 DO (`n` 是变量), 于是 case 体内多一个
!       `f2c_i4 _do_end_<n>;` —— 一个**没有初始化式**的声明。C++ 的规则与有没有
!       初始化式无关 (实测 GCC: `NT t;` 与 `NT t = ...;` 报同一条 error: 只要
!       类型的默认构造非平凡, 跳过去就是 ill-formed), 所以"只认带 `= ...` 的
!       声明"的修法并不成立; 本变体让两种形态同时在场。
!
! 数值断言(不只是能编过): 每个 case 的自检字符串都比对**内容**。缓冲区宽度
! 若被算错(截断/串味) 或 DO 上界没算对, 会打印 FAIL hits= 而不是 PASS。
!
! 判别轴: CASE 体内必须在语句中途产生一个声明, 且它后面还有别的 case 标签。
!   整数选择器保证外层 switch 本身合法, 使这条 error 成为**唯一**症状。
!
! 溯源: 语料里同族的 17 条 (`json_string_utilities.cpp` 的
!   `case backslash:` / `case "\"":` / `case slash:`, 以及 `json_value_module.cpp`
!   的 `case state_initial:` 里 `auto _f2c_sw_val_1 = c;`, LAPACK `*gedmd.cpp`
!   的 `case -1: f2c_i4 _do_end_5;`) —— 三个机制, 本变体各造一个。
!
! Fortran:  PASS (gfortran/ifort i4/i8 编译并运行, 打印自检结果, exit 0)
! alforce:  FAIL (BUILD_FAIL —— `jump to case label`, 无其它杂音)

module gap_selcase_var_mod
  implicit none

contains

  ! 结果宽度是实参的表达式: 隐藏结果缓冲区必须在调用点按**本次调用的实参**
  ! 定宽 (`f2c::retbuf(...)`), 即"先声明、后由被调子程序写入"的那条路径。
  pure function pair_up(a, b) result(res)
    character(len=*), intent(in) :: a
    character(len=*), intent(in) :: b
    character(len=(len(a) + 2*len(b))) :: res
    res = b//a//b
  end function pair_up

  ! CHARACTER 结果 + CHARACTER 选择器: 定长结果缓冲 (fstring<N>, 不是
  ! retbuf), 其 if 链在调用者的 case 体内物化 `auto _f2c_sw_val_<n>`。
  pure function upcase(c) result(res)
    character(len=1), intent(in) :: c
    character(len=1) :: res
    select case (c)
    case ('a')
       res = 'A'
    case ('b')
       res = 'B'
    case default
       res = '?'
    end select
  end function upcase

end module gap_selcase_var_mod


program gap_select_case_temp_crosses_label_variant
  use gap_selcase_var_mod
  implicit none
  integer :: k, i, n, total
  character(len=16) :: s
  character(len=1) :: c, ca, cb
  integer :: hits

  ca = 'X'
  cb = 'y'
  n = 2
  hits = 0
  do k = 1, 3
    s = ' '
    select case (k)
    case (1)
       ! 嵌套 CHARACTER SELECT —— 它的 if 链在 case 1 体内声明
       ! `auto _f2c_sw_val_<n> = ...`, 而 case 2 的标签要跳过它。
       ! C++ 的 case 标签不引入作用域, Fortran 的 CASE 体也不是作用域
       ! (F2018 11.1.3), 所以翻译器必须自己补上那对花括号。
       c = upcase('b')
       select case (c)
       case ('A')
          s = 'one-A'
       case ('B')
          ! 结果宽度 len(a)+2*len(b) 必须由本调用点算出来: 'y'+'X'+'y'
          ! = 3 个字符。宽度算成 0 或 1 都会让这里退化成 ''/'y' 而 FAIL。
          s = pair_up(ca, cb)
       case default
          s = 'one-?'
       end select
    case (2)
       ! 运行时上界的 DO: case 2 体内多一声明 `f2c_i4 _do_end_<n>;`
       ! (没有初始化式的那一种形态)。
       total = 0
       do i = 1, n
          total = total + i
       end do
       if (total == 3) then
          s = upcase('a')//'two'
       else
          s = 'bad'
       end if
    case default
       s = 'other'
    end select
    if (trim(s) == 'yXy' .or. trim(s) == 'Atwo' .or. trim(s) == 'other') hits = hits + 1
  end do

  if (hits == 3) then
    write(*,'(A)') 'gap_select_case_temp_crosses_label_variant: PASS'
  else
    write(*,'(A,I0)') 'gap_select_case_temp_crosses_label_variant: FAIL hits=', hits
    call exit(1)
  end if
end program gap_select_case_temp_crosses_label_variant
