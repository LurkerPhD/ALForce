C CODEGEN_CHECK
C Fixed-format counterpart of compiler_identity_macro_selects_the_branch.f90.
C
C The two source formats reach the lexer by different paths, and the fixed
C path has real history: a `#` in COLUMN 1 was once read as `line[6:]` and
C parsed as a statement (`#endif` became the reference `fined(_OPENMP)`),
C and its 6th character was taken for a continuation marker, which
C suppressed the previous line's EOL and let `skip_to_eol()` eat the
C directive.  A free-format sample cannot cross that path, so this file
C exists: same construct, fixed form, where the directive sits at column 1
C and the statements start at column 7.
C
C What it asserts is the same contract: conditional compilation is carried
C VERBATIM into the generated C++ (the transpiler must not evaluate it and
C drop a group), and the converter's own compiler-identity macro
C (`src/abi/mangle.py`, keyed by `--fc`) is written per configuration — so
C the same source yields different programs for gfortran and ifort.
C
C The [IFORT] NOT-assertion is deliberate: an unqualified HAS would hold in
C both configurations if the pattern merely appeared in passthrough text, so
C each pairing is required to carry its own macro AND NOT the other's.
C CHECK: HAS #ifdef F2C_COMPILER_GFORTRAN
C CHECK: HAS #else
C CHECK: HAS #endif
C CHECK: HAS v = 42
C CHECK: HAS v = 7
C CHECK[GFORTRAN]: HAS #define F2C_COMPILER_GFORTRAN
C CHECK[GFORTRAN]: NOT #define F2C_COMPILER_IFORT
C CHECK[IFORT]: HAS #define F2C_COMPILER_IFORT
C CHECK[IFORT]: NOT #define F2C_COMPILER_GFORTRAN
      PROGRAM IDMACROF
      INTEGER V
#ifdef F2C_COMPILER_GFORTRAN
      V = 42
#else
      V = 7
#endif
      WRITE (6, *) V
      END
