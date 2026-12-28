! gap_logical_array_scalar_op.f90
! Provenance: benchmark/032-openfast/openfast/modules/openfast-library/src/FAST_Solver.f90
!             (lines 126-152, FAST_SolverInit: pack(modInds, ModIDs == ... .and. scalar))
! Failure:    BUILD_FAIL — no match for 'operator&&' (operand types are
!             'f2c::arr<f2c_l4, 1>' and 'bool' / 'f2c_l4') because array_v2.h
!             only defines array-array logical operators, not array-scalar or
!             scalar-array broadcasts (F2018 10.1.5.2.2 elemental .AND./.OR.).
! Fortran:    PASS (all 4 configs: gfortran/ifort x i4/i8)
! alforce:    FAIL (BUILD_FAIL)
program gap_logical_array_scalar_op
  implicit none

  integer :: mod_inds(5), mod_ids(5)
  integer :: coupling
  logical :: flag_t, flag_f
  integer, allocatable :: r1(:), r2(:), r3(:), r4(:), r5(:), r6(:)

  mod_inds = [1, 2, 3, 4, 5]
  mod_ids  = [4, 9, 5, 4, 7]
  coupling = 2
  flag_t   = .true.
  flag_f   = .false.

  ! arr<logical> .and. scalar_bool (true and false)
  r1 = [pack(mod_inds, mod_ids == 4 .and. coupling /= 1), &
        pack(mod_inds, mod_ids == 5 .and. coupling == 1)]
  ! arr<logical> .and. scalar_logical (true and false)
  r2 = [pack(mod_inds, mod_ids == 9 .and. flag_t), &
        pack(mod_inds, mod_ids == 7 .and. flag_f)]
  ! scalar .and. arr<logical> (bool and logical scalar on LHS)
  r3 = [pack(mod_inds, (coupling /= 1) .and. mod_ids == 5), &
        pack(mod_inds, flag_t .and. mod_ids == 7)]
  ! arr<logical> .or. scalar (false and true)
  r4 = pack(mod_inds, mod_ids == 9 .or. flag_f)
  r5 = pack(mod_inds, mod_ids == 9 .or. (coupling /= 1))
  ! scalar .or. arr<logical>
  r6 = pack(mod_inds, flag_f .or. mod_ids == 4)

  if (size(r1) /= 2) stop 1
  if (r1(1) /= 1 .or. r1(2) /= 4) stop 2

  if (size(r2) /= 1) stop 3
  if (r2(1) /= 2) stop 4

  if (size(r3) /= 2) stop 5
  if (r3(1) /= 3 .or. r3(2) /= 5) stop 6

  if (size(r4) /= 1) stop 7
  if (r4(1) /= 2) stop 8

  if (size(r5) /= 5) stop 9
  if (any(r5 /= mod_inds)) stop 10

  if (size(r6) /= 2) stop 11
  if (r6(1) /= 1 .or. r6(2) /= 4) stop 12

  write(*,'(A,2I3)') 'R1:', r1
  write(*,'(A,1I3)') 'R2:', r2
  write(*,'(A,2I3)') 'R3:', r3
  write(*,'(A,1I3)') 'R4:', r4
  write(*,'(A,5I3)') 'R5:', r5
  write(*,'(A,2I3)') 'R6:', r6
  write(*,'(A)') 'PASS'
end program gap_logical_array_scalar_op
