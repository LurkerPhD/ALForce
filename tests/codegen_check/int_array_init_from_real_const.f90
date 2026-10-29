! CODEGEN_CHECK
! An INTEGER array declaration whose initializer is an array constructor of
! REAL ac-values must emit INTEGER literals.
!
! F2018 7.8: an array constructor's ac-values are converted to the declared
! type — here `integer :: a(4) = reshape((/(rz, i=1,4)/), (/4/))` with `rz`
! a REAL named constant — so the elements are integer zeros.  The generated
! C++ must spell them as integers: a braced initializer list holding `0.0`
! cannot initialize `f2c_i4` elements, because C++ refuses a narrowing
! conversion inside a braced-init-list.
!
! WHY A CODEGEN CHECK AND NOT AN e2e CASE.  The e2e harness compiles with
! `-Wno-narrowing` (tests/CMakeLists.txt), which silences exactly this
! error, so an e2e case built from this source PASSES while emitting the
! illegal literal.  A corpus build has no such flag and fails to compile —
! MYSTRAN's MODEL_STUF.cpp did:
!
!   error: narrowing conversion of '0.0' from 'double' to 'int'
!          ... F2C_ABI_MODULE(model_stuf, emg_ife) = {0.0, 0.0, ...}
!
! The assertion is on the EMITTED TEXT precisely because the build cannot
! catch it in this harness.
!
! Reference behaviour (gfortran 15.2, exit 0): prints " 0 0 0 0".
module init_mod
  implicit none
  integer :: i
  real(8), parameter :: rz = 0.0d0
  integer :: a(4) = reshape((/(rz, i=1,4)/), (/4/))
end module

program int_array_init
  use init_mod, only: a
  implicit none
  print '(4I2)', a
end program
! CHECK: NOT {0.0e0, 0.0e0, 0.0e0, 0.0e0}
! CHECK: HAS F2C_ABI_MODULE(init_mod, a) = {
