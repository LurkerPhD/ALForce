C gap_module_common_array_member - COMMON array member declared inside a
C MODULE-contained subroutine is lowered to a scalar, so array references
C become function-call syntax and the generated C++ fails to compile
C ("'iparam' cannot be used as a function").
C
C Source: MYSTRAN BANDIT_MODULE.f -- COMMON /B/ IPARAM(20) etc. inside
C module subroutines (with a preceding bare INTEGER IPARAM declaration).
C The COMMON block layout is computed correctly (common_blocks.h gets
C the right byte size), but the member reference is emitted as a scalar
C local instead of a COMMON binding, so iparam(1) does not compile.
C
C Fortran:   PASS (prints  iparam1=          42  iparam2=           7)
C deepf2c:   FAIL (g++ build error: 'iparam' cannot be used as a function)
      MODULE GAP_COMMON_ARRAY_MOD
      CONTAINS
      SUBROUTINE FOO
      INTEGER IPARAM
      COMMON /GAPB/ IPARAM(20)
      IPARAM(1) = 42
      IPARAM(2) = 7
      WRITE(*,*) 'iparam1=', IPARAM(1), ' iparam2=', IPARAM(2)
      END SUBROUTINE
      END MODULE

      PROGRAM GAP_COMMON_ARRAY_IN_MODULE
      USE GAP_COMMON_ARRAY_MOD
      CALL FOO
      END
