C CODEGEN_CHECK
C The compiler is part of what the converter is TOLD, not just what it is
C run with: `run_pipeline --fc <name>` writes the ABI selector macros into
C the generated header (src/abi/mangle.py), and the runtime branches on them
C at C++ compile time (abi_mangle.h picks the canonical .TRUE.: gfortran 1,
C ifort -1).
C
C So these macros are the one thing a codegen-check assertion genuinely
C cannot state without naming the compiler — the grammar has no "or", and an
C unqualified HAS F2C_ABI_IFORT is necessarily false wherever gfortran was
C passed.  Hence CHECK[GFORTRAN] / CHECK[IFORT].
C
C (Written that way on purpose: an assertion's PATTERN is the whole rest of
C the line, so spelling an example assertion inside prose — backticked or
C not — makes it a real one.  That is how this file first failed.)
C
C The assertions are written so that they all hold ONLY IF the filter works.
C Each compiler is asserted to carry its own macro AND NOT the other's, so
C running an [IFORT] line in a gfortran build cannot pass: it would find
C F2C_ABI_GFORTRAN present and fail its NOT.  A filter that silently did
C nothing would therefore redden this file rather than pass it.
C
C What this file does NOT mean: qualify by compiler for a shape that merely
C follows a FLAG.  `--finit-local-zero` is passed on the gfortran side only
C (ifort has no array equivalent), so the braces in `a({n}, f2c_r4{})` are a
C flag decision — pin the extent expression, which both sides share
C (dim_bound_keeps_its_parens is that case).
C CHECK[GFORTRAN]: HAS F2C_ABI_GFORTRAN
C CHECK[GFORTRAN]: NOT F2C_ABI_IFORT
C CHECK[IFORT]: HAS F2C_ABI_IFORT
C CHECK[IFORT]: NOT F2C_ABI_GFORTRAN
      PROGRAM ABIHDR
      INTEGER N
      N = 1
      IF (N .GT. 0) WRITE (6, *) N
      END
