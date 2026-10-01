C CODEGEN_CHECK
C The patterns are the EXTENT EXPRESSION, and deliberately carry NO braces.
C Two spellings exist and both are correct, so pinning either one pins the
C compiler rather than the code:
C
C   gfortran  f2c::array<f2c_r4> a({n * (n + m)}, f2c_r4{})
C   ifort     f2c::array<f2c_r4> a(n * (n + m))
C
C The braces come from -finit-local-zero, a gfortran flag (ifort's -zero
C covers scalars only and leaves arrays alone).  Asserting `{n * (n + m)}`
C therefore PASSED on gfortran and failed on both ifort configs — the test
C was pinning a spelling, not the property it names.  The CHECK mechanism
C qualifies by width (I4/I8), not by compiler, so the patterns are written
C to hold on both: the extent expression is common to every spelling, and
C the defect they forbid is still excluded on both (below).
C CHECK: HAS nmax * (nmax + maxrhs)
C CHECK: HAS n * (n + m)
C CHECK: HAS (n + m) * n
C CHECK: HAS n * (m + k)
C CHECK: NOT nmax * nmax + maxrhs
C CHECK: NOT n * n + m
C CHECK: NOT n + m * n
C CHECK: HAS n * m
C CHECK: HAS n + m * k
C CHECK: NOT n * (m)
C CHECK: NOT (n + m) * k
C
C dim_bound_keeps_its_parens — a dimension bound's parentheses must survive
C the C++ precedence rules.
C
C Source: benchmarks/lapack/TESTING/LIN/dchkab.f:113 (and zchkab the same).
C The declaration there is
C
C     REAL SWORK( NMAX*(NMAX+MAXRHS) )
C
C and the converter emitted
C
C     f2c::arr<f2c_r4> swork(nmax * nmax + maxrhs);
C
C NMAX=132, MAXRHS=16: Fortran asks for 132*148 = 19536 REALs (78144 bytes),
C C++ got 132*132+16 = 17440 (69760).  dlag2s_ then writes past the end --
C valgrind: "Invalid write of size 4 at dlag2s_ ... 0 bytes after a block of
C size 69,760" -- and the corrupted heap makes xlintstds SIGSEGV.
C
C Root cause: src/hir/dim_expr.py deliberately adds no outer parens, on the
C stated premise that "precedence is C++-identical for the integer arithmetic
C subset".  That holds only while BOTH operands are leaves.  Recursing into
C NMAX*(NMAX+MAXRHS) renders the right operand as "nmax + maxrhs" (itself
C unparenthesised) and concatenates to "nmax * nmax + maxrhs", which C++
C reassociates.  Any expression whose top-level operator binds LOOSER than a
C subtree's does the same, unary minus included (-(A+B) -> -a + b).
C
C The assertions are three claims, and the middle one is why the fix cannot
C be "always parenthesise":
C
C   * a bound whose subtree binds looser keeps its parens (a, b, e, swork);
C   * the defect's own shape is ABSENT (NOT a(n * n + m));
C   * an unambiguous bound grows NO extra parens (c, d) -- a dimension string
C     is generated in several places (declaration / section / EQUIVALENCE),
C     and an extra paren in one of them makes one dimension render two ways.
C
C Migrated from tests/unit/test_dim_bound_keeps_its_parens.py, with one
C capability traded away and it is worth naming: that test asserted EQUALITY
C (the whole extent string), this one can only assert HAS/NOT -- the CHECK
C grammar has no equality.  So a rendering that CONTAINS the right extent but
C is still wrong (`2 * n * (n + m)`) would pass here and failed there.  It
C cannot be bought back by naming the declaration (`HAS a(n * (n + m)`),
C because the declaration's punctuation is compiler-specific ({n * (n + m)}
C under -finit-local-zero).  What carries the defect-catching load is the NOT
C half: the reassociated form is asserted ABSENT, which is the shape the bug
C actually produced.  The trade is taken deliberately -- this runs in the gate
C on all four configurations and cannot be skipped, where the pytest version
C ran once.
      PROGRAM DIMPAREN
      INTEGER N, M, K
      PARAMETER ( N = 4, M = 5, K = 3 )
      REAL A( N*(N+M) )
      REAL B( (N+M)*N )
      REAL C( N*M )
      REAL D( N+M*K )
      REAL E( N*(M+K) )
      A( 1 ) = 1.0
      B( 1 ) = A( 1 )
      C( 1 ) = B( 1 )
      D( 1 ) = C( 1 )
      E( 1 ) = D( 1 )
      END
C     dchkab.f:113, minimised to the one declaration that was wrong.
      SUBROUTINE DCHKAB_MIN( NMAX, MAXRHS )
      INTEGER NMAX, MAXRHS
      REAL    SWORK( NMAX*(NMAX+MAXRHS) )
      SWORK( 1 ) = 0.0
      RETURN
      END
