! gap_poly_assign_shallow_alloc — intrinsic assignment of a derived-type value
! with an ALLOCATABLE array component into a polymorphic ALLOCATABLE component
! must DEEP-copy the component (F2018 10.2.1.3).
!
! Source: benchmark/027-dftd4/dftd4/test/unit/test_dftd4.f90
!   test_hessian_charge_failure:
!     charge%eeq_model = model          (derived type with allocatable arrays)
!     d4%mchrg = charge                 (class(mchrg_model_type), allocatable)
!     fallback%d4_model = d4
!   and the end-of-scope DEALLOCATE of charge's array components.
! Prod cycle: test/unit/test_dftd4  Failure: CRASHED (double free)
!
! Root cause (observed in the generated C++):
!   The assignment `h%item = charge` is lowered to
!     auto _f2c_asgn_rhs_1 = charge;      // copy-CTOR of ext_t
!     h.item = _f2c_asgn_rhs_1;           // class_desc::assign_value -> copy-CTOR
!   `fortran_array` declares its copy CONSTRUCTOR as `= default` (bitwise copy
!   of the descriptor, sharing the data pointer), while only `operator=` is a
!   deep copy. A derived type's implicit copy constructor therefore copies its
!   allocatable component's descriptor fields shallowly, so `h%item` shares
!   `charge%arr`'s heap block. Both explicit DEALLOCATEs (or native
!   finalization + C++ cleanup) then free the same block twice.
!
! Fortran: PASS on all reference configs (prints "PASS 6.0").
! alforce: FAIL — generated binary aborts with
!   "free(): double free detected in tcache 2" at the second DEALLOCATE.

program gap_poly_assign_shallow_alloc
  implicit none

  type :: base_t
    real, allocatable :: arr(:)
  end type base_t

  type, extends(base_t) :: ext_t
    integer :: k = 0
  end type ext_t

  type :: holder_t
    class(base_t), allocatable :: item
  end type holder_t

  type(ext_t) :: charge
  type(holder_t) :: h
  real :: s

  allocate(charge%arr(3))
  charge%arr = 2.0
  h%item = charge

  ! In Fortran h%item%arr is an independent copy of charge%arr.
  ! Freeing charge%arr leaves h%item%arr untouched and valid.
  deallocate(charge%arr)
  select type (x => h%item)
  type is (ext_t)
    s = sum(x%arr)
    deallocate(x%arr)
  end select

  if (s /= 6.0) error stop 1
  print *, 'PASS', s
end program gap_poly_assign_shallow_alloc
