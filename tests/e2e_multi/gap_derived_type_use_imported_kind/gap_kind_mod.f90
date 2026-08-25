! gap_derived_type_use_imported_kind — DERIVED-TYPE member with a USE-imported
! kind, mirroring MYSTRAN DERIVED_DATA_TYPES.f90:
!   USE PENTIUM_II_KIND, ONLY : DOUBLE
!   TYPE :: INT2_REAL1
!     INTEGER(LONG) :: Col_1
!     INTEGER(LONG) :: Col_2
!     REAL(DOUBLE)  :: Col_3
!   END TYPE
!   TYPE(INT2_REAL1), ALLOCATABLE :: STF3(:)
! DOUBLE is a USE-imported kind parameter, so the module snapshot header
! maps the member to f2c_real (4-byte float) instead of f2c_r8 (8-byte
! double): the C++ struct stride (12 B) disagrees with gfortran's native
! layout (16 B).  In the MYSTRAN mixed build SPARSE_KGGD.cpp reads the
! Fortran-filled STF3 with the wrong stride → SIGSEGV (105_one_statsub).
! This test reproduces the same cross-language layout corruption: the C++
! consumer reads the Fortran-filled A(:) with a 12-byte stride → garbage.
MODULE GAP_KIND_MOD
  INTEGER, PARAMETER :: DOUBLE = 8
END MODULE GAP_KIND_MOD
