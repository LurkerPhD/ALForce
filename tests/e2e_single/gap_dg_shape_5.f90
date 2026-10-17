! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / shape_5.f90
! Red: CPP_BUILD_FAIL -- cluster polymorphism-and-pointers
! Root cause (triage): CLASS(*)/derived-type/pointer semantics: no
! matching function for call to ‘shape(f2c::ptr_array<int>&)’
! ------------------------------------------------------------------------

! { dg-do run }
! PR 40067 - this used to segfault on an unallocated return array.
    integer, dimension(10)             :: int1d
    integer, dimension(:), pointer     :: int1d_retrieved

    allocate(int1d_retrieved(10))
    if (any(shape(int1d_retrieved) /= shape(INT1D))) STOP 1
    end
