! CODEGEN_CHECK
! Conditional compilation written in the Fortran source is carried VERBATIM
! into the generated C++, and the C++ compiler performs the branch cut.  A
! source can therefore branch on the compiler, because the converter writes
! its own compiler-identity macro into the generated banner
! (`src/abi/mangle.py::compiler_header_macros`, keyed by `--fc`).
!
! This is the one distinction the converter can express that a plain source
! macro cannot: `F2C_COMPILER_GFORTRAN` is defined for the generated code
! exactly when the converter was told `--fc gfortran`, so the same source
! yields different programs for the two pairings — which is what the
! reference compiler does with its own identity.
!
! Both branches must survive (the transpiler must NOT evaluate the condition
! itself and drop a group — the removed evaluator did, silently), and the
! macro that selects between them must be present per configuration.
!
! The [IFORT] NOT-assertion is deliberate: an unqualified HAS would hold in
! both configurations if the pattern merely appeared in passthrough text, so
! each pairing is required to carry its own macro AND NOT the other's.
! CHECK: HAS #ifdef F2C_COMPILER_GFORTRAN
! CHECK: HAS #else
! CHECK: HAS #endif
! CHECK: HAS v = 42
! CHECK: HAS v = 7
! CHECK[GFORTRAN]: HAS #define F2C_COMPILER_GFORTRAN
! CHECK[GFORTRAN]: NOT #define F2C_COMPILER_IFORT
! CHECK[IFORT]: HAS #define F2C_COMPILER_IFORT
! CHECK[IFORT]: NOT #define F2C_COMPILER_GFORTRAN
      PROGRAM IDMACRO
      INTEGER V
#ifdef F2C_COMPILER_GFORTRAN
      V = 42
#else
      V = 7
#endif
      WRITE (6, *) V
      END
