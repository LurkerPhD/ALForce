! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / pointer_remapping_9.f90
! Red: CPP_BUILD_FAIL -- cluster polymorphism-and-pointers
! Root cause (triage): CLASS(*)/derived-type/pointer semantics: no match
! for ‘operator!=’ (operand types are ‘f2c::ptr_array<int>’ and
! ‘f2c::array<int>’ {aka ‘f2c::arr<int, 1>’})
! ------------------------------------------------------------------------

! { dg-do run }
!
! PR fortran/61138
! Wrong code with pointer-bounds remapping
!
! Contributed by Tobias Burnus <burnus@net-b.de>

implicit none
integer, target :: tgt(10)
integer, target, allocatable :: tgt2(:)
integer, pointer :: ptr(:)

tgt = [1,2,3,4,5,6,7,8,9,10]
tgt2 = [1,2,3,4,5,6,7,8,9,10]


ptr(-5:) => tgt(5:)  ! Okay

if (size(ptr) /= 6 .or. lbound(ptr,1) /= -5) STOP 1
if (any (ptr /= [5,6,7,8,9,10])) STOP 2


ptr(-5:) => tgt2(5:)  ! wrongly associates the whole array

print '(*(i4))', size(ptr), lbound(ptr)
print '(*(i4))', ptr

if (size(ptr) /= 6 .or. lbound(ptr,1) /= -5) STOP 3
if (any (ptr /= [5,6,7,8,9,10])) STOP 4
end

