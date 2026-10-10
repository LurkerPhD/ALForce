! CODEGEN_CHECK
! Parametrically neutral: it exists so the module above has a USE to satisfy,
! exactly as LAPACK's SRC/la_constants.f90 does.
module LA_CONSTANTS
   integer, parameter :: sp = kind(1.e0)
end module LA_CONSTANTS
