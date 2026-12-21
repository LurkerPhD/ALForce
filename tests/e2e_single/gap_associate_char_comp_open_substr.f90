! gap_associate_char_comp_open_substr: open-bounded substring (:hi and lo:)
! on an ASSOCIATE name bound to a deferred-length allocatable CHARACTER
! component of a derived type.
!
! Source: benchmark/028-tblite/tblite/src/tblite/double_dictionary.f90
!         (load_from_file: associate(path => records(irec)%name),
!          path(:len(prefix)) /= prefix, label = path(len(prefix) + 1:))
!
! Failure: alforce emits path(f2c::sec::upto(8)) and path(f2c::sec::from(8 + 1))
!          on f2c::char_component_ref, which has no operator()(upto_bound) or
!          operator()(from_bound) overload.
program gap_associate_char_comp_open_substr
   implicit none

   type :: record_t
      character(len=:), allocatable :: name
   end type record_t

   type(record_t), allocatable :: records(:)
   character(len=:), allocatable :: label
   character(len=*), parameter :: prefix = "tblite0_"
   integer :: irec, matched, rejected

   allocate(records(2))
   records(1)%name = "tblite0_alpha"
   records(2)%name = "other00_beta"

   matched = 0
   rejected = 0
   do irec = 1, size(records)
      associate(path => records(irec)%name)
         if (len(path) <= len(prefix)) stop 1
         if (path(:len(prefix)) /= prefix) then
            rejected = rejected + 1
         else
            label = path(len(prefix) + 1:)
            if (label /= "alpha") stop 2
            if (len(label) /= 5) stop 3
            matched = matched + 1
            print '(A,1X,I0)', label, len(label)
         end if
      end associate
   end do

   if (matched /= 1 .or. rejected /= 1) stop 4
   print '(A,1X,I0,1X,I0)', "PASS", matched, rejected
end program gap_associate_char_comp_open_substr
