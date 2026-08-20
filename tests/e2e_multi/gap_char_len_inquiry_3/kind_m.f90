! gap_char_len_inquiry_3 — CHARACTER(LEN(<external char var>)) length mapped
! to f2c::fstring<1> when the length source carries a CROSS-MODULE length
! expression AND the consumer unit is processed before the provider unit.
!
! Source: benchmarks/MYSTRAN/Source/Modules/PENTIUM_II_KIND.f90 +
!         benchmarks/MYSTRAN/Source/Modules/SCONTR.f03 +
!         benchmarks/MYSTRAN/Source/Modules/DOF_TABLES.f90 +
!         benchmarks/MYSTRAN/Source/UTIL/WRITE_TSET.f90
!   PENTIUM_II_KIND: INTEGER, PARAMETER :: BYTE = 1
!   SCONTR:          CHARACTER(2*BYTE) :: TSET_CHR_LEN = '  '   ! BYTE is USE-imported
!   DOF_TABLES:      CHARACTER(LEN(TSET_CHR_LEN)), ALLOCATABLE :: TSET(:,:)
!   WRITE_TSET:      WRITE(F06,58) ..., (TSET(I,J),J=1,MTSET)  with 58 FORMAT 6(7X,A2)
!
! Prod cycle: WRITE_TSET  Failure: DIFF (Benchmark/EB-AQ3U2S004-GIV.DAT,
!             21 diffs — the TSET table shows 1-char fields S/G/L instead of
!             2-char fields SG/SB/L)
!
! Fortran:   PASS (A2 format prints 2-char fields 'SG SB L')
! deepf2c:   FAIL (DIFF — TSET lowered to f2c::fstring<1>, A2 prints 1 char)
!
! Root cause: SCONTR's CHARACTER(2*BYTE) length is a specification expression
! over a USE-imported named constant (BYTE from PENTIUM_II_KIND), so the
! parser cannot fold it — CharLenResolutionPass resolves it unit by unit, in
! hir_units order.  The pipeline sorts source files by path, so DOF_TABLES.f90
! (consumer of LEN(TSET_CHR_LEN)) is processed BEFORE SCONTR.f03 (provider):
! the LEN() inquiry reads the global symbol's still-unresolved placeholder
! length 1 and TSET degrades to f2c::fstring<1>.
!
! The three files MUST be named so the consumer sorts before the provider
! (dof_m < kind_m < scontr_m): with the opposite order the LEN() inquiry is
! resolved correctly and the bug does not reproduce (see gap_char_len_inquiry
! / _2, which cover the literal-length variants).

! MODULE KIND_M equivalent (PENTIUM_II_KIND.f90: INTEGER, PARAMETER :: BYTE = 1)
module kind_m
  implicit none
  integer, parameter :: byte = 1
end module kind_m
