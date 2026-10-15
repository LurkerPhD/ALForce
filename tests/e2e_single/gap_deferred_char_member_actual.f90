! gap_deferred_char_member_actual — 一个「延迟长度 CHARACTER 分量」作为实参
! (``h%name``, ``character(len=:), allocatable``) 传给 assumed-length 哑元时,
! 它的隐藏长度槽必须是该对象的运行期 LEN, 而不是字面量 0。
!
! 判别轴 = 「经分量取字符」这一共同机制不是判据:
!   ARM 1 是表达式形式的调用(``feq(h%name,'x')``),
!   ARM 2 是同一声明、同一实际、同属性的 STATEMENT 形式(``call nlen(h%name,n)``),
!   生成端今天已经通过临时量 ``.size()`` 传对了 —— 把「分量 + 延迟长度」这一
!   共同点从判据里排除; 只有「表达式形式的调用点没有符号可查、于是长度落到
!   字面 0」这一条能让本用例变红。
!
! 参考编译器: gfortran 两臂都得到正确长度(1)。
! 生成端(修前): feq 收到 ``_f2c_len_a = 0`` ⇒ len(a)=0 ≠ len(b)=1 ⇒ 假。
! 且对象半也被写成 ``f2c_arg(h.name)`` —— 那是 f2c_arg 的 descriptor 重载,
! 交出的是 ``fortran_char`` 描述符本身, 不是它的缓冲。
!
! 来源: benchmark/016-json-fortran json_value_module.F90:1344
!   is_equal = json%name_strings_equal(p%name, name)
! 生成端发成 ``name_strings_equal(p.name, name, 0, len)`` ⇒ name1 是 0 长视图,
! ``name1 == name2`` 恒假 ⇒ json_value_get_child_by_name 对每个子节点都报
! "child variable x was not found" ⇒ jf_test_20 的 ``json%get(p,'x',element)``
! 取不到指针, element 保持 null, 随后 ``json%insert_after(element,2,new)``
! 解引用空指针 ⇒ SIGSEGV。
!
! Fortran:   PASS (gfortran 编译+运行, 打印 OK)
! alforce:   FAIL (DEFERRED_CHAR_MEMBER_CHECK: BAD count=...)

module gdcm_m
  implicit none

  type :: holder
     character(len=:), allocatable :: name
  end type holder

contains

  ! 表达式形式被调用的函数: 两个 assumed-length CHARACTER 哑元
  logical function same_len(a, b)
    character(len=*), intent(in) :: a, b
    same_len = (len(a) == len(b)) .and. (a == b)
  end function same_len

  ! STATEMENT 形式(对照臂): 同一实际、同一属性, 今天已正确
  subroutine get_len(s, n)
    character(len=*), intent(in) :: s
    integer, intent(out)        :: n
    n = len(s)
  end subroutine get_len

end module gdcm_m


program gap_deferred_char_member_actual
  use gdcm_m
  implicit none
  type(holder) :: h
  integer      :: n
  integer      :: bad

  bad = 0
  h%name = 'x'                       ! 延迟长度分量, LEN = 1

  ! ARM 1(判据): 表达式形式的调用, 隐藏长度必须来自 h%name 自身的 LEN
  if (.not. same_len(h%name, 'x')) bad = bad + 1

  ! ARM 2(对照): STATEMENT 形式, 已经正确
  n = 0
  call get_len(h%name, n)
  if (n /= 1) bad = bad + 1

  ! 长度是可变的: 说明这不是「某个固定宽度漏填」
  h%name = 'abcdef'
  if (.not. same_len(h%name, 'abcdef')) bad = bad + 1

  if (bad == 0) then
     print *, 'DEFERRED_CHAR_MEMBER_CHECK: OK'
  else
     print *, 'DEFERRED_CHAR_MEMBER_CHECK: BAD count=', bad
  end if
end program gap_deferred_char_member_actual
