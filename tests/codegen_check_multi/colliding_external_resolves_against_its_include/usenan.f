C CODEGEN_CHECK
C A bare EXTERNAL whose name collides with a module procedure must resolve
C consistently: the spelling the CALLER emits must be the spelling declared
C by a header the caller includes.
C
C LAPACK ships TWO sources defining a procedure named SISNAN:
C
C     sisnan.f       -- a plain external, mangled   F2C_ABI_PROC(sisnan)
C     la_xisnan.F90  -- module LA_XISNAN's module procedure, mangled
C                       F2C_ABI_MODULE(la_xisnan, sisnan)
C
C A caller with no USE -- every test driver: `cgbt02.f:180` says
C `EXTERNAL LSAME, SCASUM, SISNAN, SLAMCH` -- had its CALL resolved to one
C spelling and its INCLUDE resolved to the other's header.  The call then
C names a symbol no header the caller includes declares, which cannot
C compile regardless of which definition was intended.  This was the largest
C single class in the LAPACK all-C++ build (288 error lines,
C "error: '__la_xisnan_MOD_sisnan' was not declared in this scope").
C
C WHAT IS PINNED is that the two resolutions AGREE -- not which of the two
C SISNANs LAPACK means, which is a separate question.  The assertions are
C anchored to THE CALLER'S OWN CALL, i.e. to the plain-external spelling with
C THIS unit's actual argument (`f2c_arg(temp)`), because that spelling occurs
C in exactly one place: an unanchored `F2C_ABI_PROC(sisnan)` would also match
C sisnan.h's declaration and sisnan.cpp's definition, which resolve in every
C version and would make the check guard nothing.  For the same reason the
C module spelling is asserted ABSENT only in its caller form; the module's
C own declaration `F2C_ABI_MODULE(la_xisnan, sisnan)(void* _p_x)` legitimately
C remains in the merged text.
C
C CHECK: HAS f2c::abi_call(F2C_ABI_PROC(sisnan), temp)
C CHECK: NOT f2c::abi_call(F2C_ABI_MODULE(la_xisnan, sisnan), temp)
      LOGICAL FUNCTION USENAN( TEMP )
      IMPLICIT NONE
      REAL, INTENT(IN) :: TEMP
      LOGICAL SISNAN
      EXTERNAL SISNAN
      USENAN = SISNAN( TEMP )
      RETURN
      END
