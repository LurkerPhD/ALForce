PROGRAM GAP_ALLOC_CHAR_DEFERRED_LEN
! Deferred-length allocatable character allocated via
!   ALLOCATE(CHARACTER(LEN=expr) :: var)
! deepf2c lowers this to `character.resize(f2c::len(expr));` treating the
! CHARACTER keyword as a variable name -> C++ build fails.
   IMPLICIT NONE
   CHARACTER(LEN=:), ALLOCATABLE :: STR
   CHARACTER(LEN=5) :: PREFIX

   PREFIX = 'HELLO'
   ALLOCATE(CHARACTER(LEN(PREFIX)) :: STR)
   STR = PREFIX
   WRITE(*,*) LEN(STR), TRIM(STR)
END PROGRAM GAP_ALLOC_CHAR_DEFERRED_LEN
