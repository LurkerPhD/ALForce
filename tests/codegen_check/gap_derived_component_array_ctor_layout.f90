! CODEGEN_CHECK
! ------------------------------------------------------------------------
! Source: 035-dftbplus / src/dftbp/solvation/born.F90 (triggered by app/dftb+/dftbplus.f90)
! Cycle:  dftbplus (bisect 007.log, 17 solvation/gb*, gbsa*, alpb* tests SIGSEGV)
! Crash:  free(0x3ff0000000000000) in tgbparameters::~tgbparameters -> obc.~arr()
!         (0x3ff0000000000000 is IEEE-754 double 1.00_dp from Fortran obc(1))
! Layout: gfortran sizeof(TGBParameters)=144 (obc=24B inline at offset 40),
!         C++ born.h sizeof(tgbparameters)=304 (obc=184B f2c::array<f2c_r8> at offset 40);
!         gfortran sizeof(TGeneralizedBorn)=1040 vs C++ 1200 (+160B exactly).
! Root cause: fixed-size derived-type array component with array-constructor
!         default initializer emits f2c::array<T, 1>({...}) instead of a braced
!         list, so _member_init_fits_inline_storage drops f2c::ext<...>, f2c::own
!         and emits a heap/small_buffer f2c::array<T> container.
! Siblings: dftbplusu.F90 (indices, names), negfvars.F90 (eFermi).
! ------------------------------------------------------------------------
! CHECK: HAS f2c::array<f2c_r8, 1, f2c::ext<3, 1>, f2c::own> obc = {
! CHECK: NOT f2c::array<f2c_r8> obc
module mod_gap_gb_obc
  implicit none
  integer, parameter :: dp = 8

  type :: tgbparameters
    real(dp) :: freeEnergyShift = 0.0_dp
    real(dp) :: keps = 1.0_dp
    real(dp) :: dielectricConstant
    real(dp) :: bornScale = 1.0_dp
    real(dp) :: bornOffset = 0.0_dp
    real(dp) :: obc(3) = [1.00_dp, 0.80_dp, 4.85_dp]
    real(dp), allocatable :: vdwRad(:)
    real(dp) :: alpbet = 0.0_dp
    integer :: kernel = 1
  end type tgbparameters
end module mod_gap_gb_obc
