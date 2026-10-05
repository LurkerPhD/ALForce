! gap_use_external_len_param_char — a converted subroutine declares a LOCAL
! CHARACTER variable whose length is ``LEN=LEN(<module PARAMETER>)`` and
! initializes it.  alforce drops the declaration entirely (no `subr_name`
! variable is emitted), so the generated C++ references an undeclared
! identifier → BUILD_FAIL.
!
! Source: benchmarks/MYSTRAN/Source/EMG/EMG1/ELMGM1.f90
!   USE SCONTR, ONLY : BLNK_SUB_NAM
!   CHARACTER(LEN=LEN(BLNK_SUB_NAM)):: SUBR_NAME = 'ELMGM1'
!   WRITE(ERR,1954) SUBR_NAME, MOFFSET, ELGP, TYPE
! Prod cycle: EMG/EMG1/ELMGM1  Failure: BUILD_FAIL
!   ELMGM1.cpp: error: 'subr_name' was not declared in this scope
!
! Root cause: the local CHARACTER declaration's length specifier is
! ``LEN(<external-module PARAMETER>)``.  The LEN specifier references a
! USE-imported PARAMETER (BLNK_SUB_NAM), and alforce fails to resolve the
! length, dropping the local variable declaration while still emitting the
! reference.
subroutine report(id)
  use gap_len_mod, only: blnk_sub_nam
  implicit none
  integer, intent(in) :: id
  character(len=len(blnk_sub_nam)) :: subr_name = 'SUB1'
  if (id == 1) then
    write(6, '(a)') subr_name
  else
    write(6, '(a)') 'OTHER'
  endif
end subroutine report
