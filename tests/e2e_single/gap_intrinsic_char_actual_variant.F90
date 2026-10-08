! gap_intrinsic_char_actual_variant.F90
!
! 判别变体 (discriminating variant) of gap_intrinsic_char_actual.F90.
!
! 基线只经泛型派发用到 TRIM 与 ADJUSTL 两个内建。一个"在
! ExprTypeResolutionPass 里把这两个名字写死"的代理修法能通过基线 —— 因为基线的
! 判别实参只落在它们身上。本变体改用【同一族】的 ADJUSTR, 该代理修法必然失败
! (ADJUSTR 呼叫点仍留 cpp_type=None -> H008), 而读取族的权威表
! (`src/intrinsics.py` 的 CHARACTER_RESULT_INTRINSICS) 的修法则通过。
!
! 语义权威: 内建的结果类型由标准按【族的身份】固定, 与实参 kind 无关 ——
!   ADJUSTR(STRING) -> CHARACTER(k,LEN=n)   (F2018 16.9.14)
! 与基线用到的 TRIM (16.9.196) / ADJUSTL (16.9.12) 是同一条规则, 而基线的
! 判别实参只覆盖其中两支 ⇒ 只锁一个"名单"的修法在族内第三支上失败。
!
! 第二个实参是【拼接结果】而不是裸变量: `trim(buf)//'!'` 的 cpp_type 来自
! `//` 规则 (CppStringType), 它进泛型派发与 ADJUSTR 走的是同一张族表 —— 两条
! 路径在同一个点上被检验。
!
! Fortran:   通过 (gfortran: int=7 / text len=6 [    hi] / text len=4 [hi !])

module gap_char_actual_variant_mod
  implicit none
  type :: emit_t
  contains
    procedure :: emit_int
    procedure :: emit_text
    generic, public :: emit => emit_int, emit_text
  end type emit_t
contains
  subroutine emit_int(self, n)
    class(emit_t), intent(in) :: self
    integer, intent(in) :: n
    print '(A,I0)', 'int=', n
  end subroutine emit_int

  subroutine emit_text(self, s)
    class(emit_t), intent(in) :: self
    character(len=*), intent(in) :: s
    print '(A,I0,A,A,A)', 'text len=', len_trim(s), ' [', trim(s), ']'
  end subroutine emit_text
end module gap_char_actual_variant_mod

program gap_intrinsic_char_actual_variant
  use gap_char_actual_variant_mod
  implicit none
  type(emit_t) :: o
  character(len=6) :: buf
  buf = 'hi'
  call o%emit(7)                  ! integer actual -> emit_int, 7
  call o%emit(adjustr(buf))       ! ADJUSTR's result is CHARACTER -> emit_text
  call o%emit(trim(buf) // ' !')  ! concatenation is CHARACTER -> emit_text
end program gap_intrinsic_char_actual_variant
