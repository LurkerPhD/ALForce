! gap_char_retbuf_concat_call_argument — a CHARACTER concatenation used as an
! argument to another CHARACTER-returning function must give that call site's
! own result buffer a real (numbered) slot; a concat one of whose operands is
! a FUNCTION CALL must not collapse to the bare result-buffer name with a
! literal 0 length.
!
! 判别轴 = 拼接 `f(...) // 'lit'` 作为**另一个函数调用的实参**。这里叠了两层:
! (1) 拼接左操作数是 CHARACTER*(*) 结果缓冲区 `fortran_char`, 而
!     `fortran_char + std::string` 没有重载(<string> 的 operator+ 是模板,
!     模板推导不做用户定义转换, 隐式 `operator const char*` 进不了候选集);
! (2) 该实参的**隐藏长度**由分类器按静态宽度给出 —— 拼接类型是
!     `CppStringType(length=0)`(deferred), 于是长度发成字面 0,
!     被调过程收到空串(这不是编不过, 而是 DIFF)。
!
! Fortran:   PASS (4 配置编译+运行, 打印 PASS)
! alforce:   FAIL (第(1)层已修 —— fortran_char 拼接重载; 第(2)层未修, 现为 DIFF)

module gap_rbc_m
  implicit none
contains
  function tag() result(t)
    character(len=:), allocatable :: t
    t = 'T'
  end function tag

  function join2(a, b) result(r)
    character(len=*), intent(in) :: a, b
    character(len=:), allocatable :: r
    r = a // b
  end function join2

  subroutine check()
    character(len=:), allocatable :: s
    ! the concat tag()//'!' is the FIRST argument to join2 — its buffer is the
    ! call site's own, and its width crosses a procedure-call node.
    s = join2(tag() // '!', 'X')
    if (s == 'T!X') then
       print *, 'PASS'
    else
       print *, 'FAIL'
    end if
  end subroutine check
end module gap_rbc_m

program gap_char_retbuf_concat_call_argument
  use gap_rbc_m
  implicit none
  call check()
end program gap_char_retbuf_concat_call_argument
