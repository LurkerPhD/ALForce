!> Minimal reproduction for ASSOCIATE binding to an allocatable derived-type
!> array element: `associate(par => c%record(i))`.
!> Root cause: in src/alforce/lowering/_stmt_constructs.py
!> (`_lower_associate_construct`), `is_lv` is gated on
!> `not isinstance(tgt_expr, (CppFunctionCall, CppSliceRef, CppSubstringRef))`.
!> Because `c%record(i)` lowers to a `CppFunctionCall` (`c.record(i)`), alforce
!> emits `auto par = c.record(i);` (a value copy) instead of
!> `auto &par = c.record(i);`, so writes to `par%...` never update `c%record(i)`.
program gap_associate_array_elem_copy
   implicit none
   type :: rec_t
      integer :: num = 0
      real :: val = 0.0
      integer, allocatable :: items(:)
   end type rec_t
   type :: container_t
      type(rec_t), allocatable :: record(:)
   end type container_t

   type(container_t) :: c
   integer :: i

   allocate(c%record(3))
   do i = 1, 3
      associate(par => c%record(i))
         par%num = i
         par%val = real(i) * 1.5
         allocate(par%items(i))
         par%items = i * 10
      end associate
   end do

   do i = 1, 3
      if (c%record(i)%num /= i) stop 1
      if (abs(c%record(i)%val - real(i) * 1.5) > 1.0e-6) stop 2
      if (.not. allocated(c%record(i)%items)) stop 3
      if (size(c%record(i)%items) /= i) stop 4
      if (any(c%record(i)%items /= i * 10)) stop 5
   end do

   print *, "PASS", c%record(1)%num, c%record(3)%num, sum(c%record(3)%items)
end program gap_associate_array_elem_copy
