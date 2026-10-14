! Originating production failure:
!   corpus 016-json-fortran, stem test/jf_test_46.F90 (family E), state
!   BUILD_FAIL -- the ONLY remaining error in the all-C++ baseline:
!
!     jf_test_46.cpp:116:132: error: ambiguous overload for 'operator!='
!       (operand types are 'f2c::array<int, 1, f2c::abi>'
!                         {aka 'f2c::fortran_array<int, 1>'} and 'f2c_i4')
!         ... any(cvec2 != cvec_default) || f2c::any(ilen != f2c_i4(1)) ...
!
!   Corpus source (jf_test_46.F90):
!     integer(IK),dimension(:),allocatable :: ilen          ! :39
!     ... any(ilen /= 1_IK) ...                             ! :104 and 7 more
!
! ROOT CAUSE -- in the runtime's overload set, not in this program:
!   src/runtime/array_v2.h emits TWO element-wise array-vs-scalar macro
!   families whose enable_if guards are not disjoint for an ARITHMETIC
!   scalar:
!
!     F2C_ARR_EW_CMP_SCALAR    (line ~2983): _has_to_arr<A>
!                                            && !_is_arrs_section_v<A>
!                                            && is_arithmetic_v<S>
!     F2C_ARR_EW_EQ_CMP_SCALAR (line ~3014): _has_to_arr<A>
!                                            && !_is_arrs_section_v<A>
!                                            && _cmp_scalar_ok_v<S, elem>
!
!   _cmp_scalar_ok_v<S,T> is is_arithmetic_v<S> || (comparable, non-array),
!   so for S = int the second family's guard is a STRICT SUPERSET of the
!   first -- both define operator== and operator!= over the SAME parameter
!   list (const A&, S) with the SAME return type, so neither is more
!   specialized and the expression is AMBIGUOUS.
!
! DISCRIMINANT AXIS -- the CONTAINER the array arrives in, nothing else:
!   * CONTROL arm, plain local fixed array -> lowered as f2c::array<int,1>
!     (arr<T,N>), for which the MORE-SPECIALIZED arr-only overload
!     F2C_ARR_CMP_SCALAR_OP(const arr<T,N>&, S) wins partial ordering, so
!     the expression resolves TODAY.  GREEN before and after.
!   * RED arm, ALLOCATABLE array -> bound as the descriptor
!     f2c::array<int,1,f2c::abi> (f2c::fortran_array<int,1>); the arr-only
!     overload cannot deduce T,N from it, so only the two to_arr() families
!     remain and BOTH are enabled -> ambiguous.  RED before the fix.
!   Same element type (default INTEGER) and same scalar on BOTH arms; only
!   the container differs.
!
! FIX: the equality family is the WIDENING (non-arithmetic comparable
!   scalars: CHARACTER, fstring); its guard must be restricted to its
!   non-arithmetic half, exactly as F2C_ARR_EQ_CMP_SCALAR_OP already does
!   for the arr-only group.  The arithmetic half then belongs to exactly one
!   family, and both families keep every intended caller.
!
! Reproduces: an integer array compared element-wise with a scalar inside
! ANY(), for both == and /= (the two operators BOTH families define).

PROGRAM GAP_ALLOC_INT_ARRAY_SCALAR_RELATIONAL
  IMPLICIT NONE
  INTEGER, DIMENSION(3) :: LOC
  INTEGER, DIMENSION(:), ALLOCATABLE :: AL

  LOC(1) = 1
  LOC(2) = 2
  LOC(3) = 3

  ALLOCATE(AL(3))
  AL(1) = 1
  AL(2) = 2
  AL(3) = 3

  ! CONTROL arm: plain local fixed array (arr<int,1>).
  WRITE(*,'(A,L1)') 'LOC EQ 2 = ', ANY(LOC == 2)
  WRITE(*,'(A,L1)') 'LOC NE 2 = ', ANY(LOC /= 2)
  WRITE(*,'(A,L1)') 'LOC EQ 9 = ', ANY(LOC == 9)
  WRITE(*,'(A,L1)') 'LOC NE 9 = ', ANY(LOC /= 9)

  ! RED arm: allocatable array (fortran_array<int,1> descriptor).
  WRITE(*,'(A,L1)') 'AL EQ 2 = ', ANY(AL == 2)
  WRITE(*,'(A,L1)') 'AL NE 2 = ', ANY(AL /= 2)
  WRITE(*,'(A,L1)') 'AL EQ 9 = ', ANY(AL == 9)
  WRITE(*,'(A,L1)') 'AL NE 9 = ', ANY(AL /= 9)

  ! Self-check: the two arms must agree element for element.
  IF (ANY(LOC == 2) .NEQV. ANY(AL == 2)) STOP 1
  IF (ANY(LOC /= 2) .NEQV. ANY(AL /= 2)) STOP 1
  IF (ANY(LOC == 9) .NEQV. ANY(AL == 9)) STOP 1
  IF (ANY(LOC /= 9) .NEQV. ANY(AL /= 9)) STOP 1

  WRITE(*,'(A)') 'SELF-CHECK-OK'
END PROGRAM GAP_ALLOC_INT_ARRAY_SCALAR_RELATIONAL
