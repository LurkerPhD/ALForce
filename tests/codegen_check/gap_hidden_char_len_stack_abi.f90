! CODEGEN_CHECK
! Provenance: benchmark/035-dftbplus/dftbplus/src/dftbp/reks/reksinterface.F90
!   subroutine getReksGradients(..., autotestTag, taggedWriter, this, ...)
!   called from src/dftbp/dftbplus/main.F90:1775 (transpiled to main.cpp:1722
!   calling native gfortran reksinterface.f90 in libdftbplus.a).
!
! Failure (build_dftbplus/bisect_logs/064.log, 6 REKS tests SIGSEGV exit 139):
!   In C2H4_3SSR_rangesep, C6H8_rangesep_extchrg_nac, PSB3_2SSR_rangesep,
!   PSB3_2SSR_rangesep_extchrg, PSB3_2SSR_rangesep_extchrg_blur, and
!   PSB3_2SSR_rangesep_tuning, main.cpp calls getreksgradients with the literal
!   "autotest.tag" (length 12). The hidden length argument is arg #31 (on the
!   x86-64 stack). Because reksinterface.h:145 declares `f2c_i4 _f2c_len_autotesttag`
!   (32-bit int), the C++ caller narrows f2c::abi_call's 64-bit f2c_len_t to
!   f2c_i4 and performs a 32-bit stack store, leaving the upper 32 bits dirty
!   (0x00005555). Native gfortran reads all 64 bits (0x000055550000000c =
!   93823560581132) and SIGSEGVs inside _gfortran_st_inquire.
!
! Root cause:
!   src/alforce/type_mapping.py:721 f2c_len_type_name() returns "f2c_i4" (32-bit),
!   while both gfortran and ifort on x86-64 Linux pass/read hidden CHARACTER
!   lengths as 64-bit size_t (src/alforce/abi/names.py abi_len_type_name() ->
!   "f2c::f2c_len_t", src/alforce/runtime/abi_mangle.h using f2c_len_t =
!   std::size_t). Verified by disassembly on both compilers:
!     gfortran: mov 0x230(%rsp), %r10; mov %r10, (%rax)
!     ifort:    mov 0x70(%rsp),  %rax; mov %rax, (%r10)
!
! CHECK: NOT f2c_i4 _f2c_len_autotesttag
! CHECK: HAS f2c::f2c_len_t _f2c_len_autotesttag
module gap_hidden_char_len_stack_abi_mod
  implicit none
contains
  subroutine callee_stack_char_len(a1, a2, a3, a4, a5, a6, autotesttag, out_len)
    integer, intent(in) :: a1, a2, a3, a4, a5, a6
    character(*), intent(in) :: autotesttag
    integer(8), intent(out) :: out_len
    out_len = len(autotesttag, kind=8)
    if (a1 + a2 + a3 + a4 + a5 + a6 < 0) print *, autotesttag
  end subroutine callee_stack_char_len

  subroutine caller_literal_char_len(out_len)
    integer(8), intent(out) :: out_len
    call callee_stack_char_len(1, 2, 3, 4, 5, 6, "autotest.tag", out_len)
  end subroutine caller_literal_char_len
end module gap_hidden_char_len_stack_abi_mod
