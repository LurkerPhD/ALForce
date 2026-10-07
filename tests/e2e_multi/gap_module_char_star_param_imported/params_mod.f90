! A module-scope CHARACTER(LEN=*), PARAMETER is a named constant whose length
! is that of its value (F2018 7.4.4.2), so its type is not yet known when the
! USE table is built (ModuleUsePass runs before the CHARACTER-length pass)
! even though the module-scope symbol already carries it.
!
! user.f90 is a DIFFERENT translation unit (converted separately): the
! constants must reach its export set, or the reference resolves to nothing
! (H007) and the constant is silently unusable from another file.
module params_mod
  implicit none
  character(len=*),parameter :: slash = '/'
  character(len=*),parameter :: greet = 'hello'
end module params_mod
