! gap_char_case_named_constant_switch — CHARACTER 的 SELECT CASE, 其 case 值
! 是**具名常量**而非字面量时, 分派判不出"这是字符选择", 把整条 SELECT 发成
! C++ `switch`(要求整型控制表达式) → `error: switch quantity not an integer`。
!
! 语料(016-json-fortran, 整批全 C++ 的 sweep, build_jsonfortran/f2c_log/baseline.log,
! family `switch quantity not an integer` 2x):
!   * src/json_string_utilities.F90:542  (escape_string)
!         select case(c)                 ! case(backslash) / case(quotation_mark)
!         c 是 character(len=1) 哑元; backslash / quotation_mark 是
!         json_parameters 里的 CHARACTER PARAMETER(achar(92,kind=CK) / CK_'"')
!   * src/json_value_module.F90:4521     (json_get_by_path_default)
!         select case(c)                 ! 同样是 parameter 作 case 值
!   对应生成的 C++(json_string_utilities.cpp:295 / json_value_module.cpp:4521):
!         switch (c) {                   // c 是 f2c::fstring<1>
!             case "\\": ...             // case 标签本身也成了字符串字面量
!
! 根因(语义权威 = 选择子的类型, 记在 case 值上):
!   `_selects_on_character`(src/lowering/stmt_hir.py:3437) 只检查
!   `getattr(bound, 'lit_type', None) == 'CHARACTER'`。**具名常量**作 case 值时,
!   该 bound 是 HirVariable(记录的不是 lit_type), 于是判为"非字符选择", 走
!   `CppSwitch` 分支而不是 `_lower_select_case_as_if_chain`。同文件已存在
!   `tests/e2e_single/character_select_is_not_a_switch.f90`, 但那份用**字面量**
!   (`case ('-o')`) 作选择子 —— lit_type 命中, 已修好并长期为绿。本案例是同一
!   判据**遗漏字面量以外形态**的那一半。
!
! 判别轴 = case 值是不是字面量。字面量 `case ('a')` → if 链(已对); 具名常量
!   `case (bs)` → switch(错)。本 fixture 两种都放进对照: 具名常量走的是坏路径。
!
! Fortran:   PASS (4 个配置编译+运行, 打印 PASS, stderr 干净)
! alforce:   FAIL (BUILD_FAIL — switch quantity not an integer)

module gap_char_params
  implicit none
  character(len=*),parameter :: backslash = achar(92)
  character(len=*),parameter :: quotation = '"'
contains

  subroutine classify(c, tag)
    character(len=1),intent(in)  :: c
    character(len=8),intent(out) :: tag
    ! 具名常量作 case 值 —— 分派漏判, 整条 SELECT 被发成 switch
    select case (c)
    case (backslash)
       tag = 'backslsh'
    case (quotation)
       tag = 'quote'
    case default
       tag = 'other'
    end select
  end subroutine classify

end module gap_char_params

program gap_char_case_named_constant_switch
  use gap_char_params
  implicit none
  character(len=8) :: t
  integer          :: nbad

  nbad = 0

  call classify('"', t)
  if (t /= 'quote')    nbad = nbad + 1

  call classify(achar(92), t)
  if (t /= 'backslsh') nbad = nbad + 1

  call classify('x', t)
  if (t /= 'other')    nbad = nbad + 1

  if (nbad == 0) then
     print *, 'PASS'
  else
     print *, 'FAIL', nbad
  end if
end program gap_char_case_named_constant_switch
