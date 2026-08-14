! gap_use_kind_allocatable_real — converted subroutine that USE-imports the
! module ALLOCATABLE array ME and references it through a whole-array
! assignment and array subscripts.  deepf2c's ModuleUsePass re-parses the
! external module source and reads only Declaration.kind (=0 for a
! USE-imported kind name), ignoring kind_name="DOUBLE", so ME's element type
! degrades to bare REAL → f2c_real (4-byte float).  The generated .h declares
!   extern f2c::fortran_array<f2c_real, 2> F2C_ABI_MODULE(gap_model_mod, me)
! while the native module's storage is 8-byte REAL*8 → element access is
! mis-strided and the C++ output corrupts ME.
!
! Source: benchmarks/MYSTRAN/Source/EMG/EXPAND_MASS_DOFS.f90
!   USE MODEL_STUF, ONLY : ELGP, ME
!   ME(:,:) = ZERO
!   ME(KI + L, KJ + L) = M_1DOF(I,J)
! Prod cycle: EMG/EXPAND_MASS_DOFS  Failure: DIFF (21 diffs,
!   SB-HEXA08-02-02-020-CANT-AR1-RED-2x2x2.DAT, Total mass = 1.7e-312 garbage)
subroutine expand(m1)
  use gap_model_mod, only: me
  implicit none
  real(8), intent(inout) :: m1(2,2)
  integer :: i, j
  me(:,:) = 0.0d0
  do i = 1, 2
    do j = 1, 2
      me(i,j) = m1(i,j)
    enddo
  enddo
end subroutine expand
