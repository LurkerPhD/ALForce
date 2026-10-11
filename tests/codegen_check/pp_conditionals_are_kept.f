C CODEGEN_CHECK
C
C The TEXT half of "preprocessor conditionals are carried through": a
C codegen-check is converted but never run, so these assertions see the emitted
C directives themselves.  The RUN half -- that the C++ preprocessor actually
C cuts the branch gfortran cuts -- is
C tests/e2e_single/cpp_conditional_branch.F, which builds the same shapes and
C compares stdout (a swallowed `#endif` there is a build failure).
C
C CHECK: HAS #ifdef SOME_UNDEFINED_MACRO
C CHECK: HAS no_such_function
C CHECK: HAS #if SOME_MACRO > 1
C CHECK: COUNT 2 #if defined(_OPENMP)
C CHECK: HAS omp_get_num_threads
C
C `COUNT 2` is load-bearing and `HAS` cannot replace it: the first guard is
C satisfied by the second, so dropping either one still leaves `HAS
C #if defined(_OPENMP)` true.  The two guards hold their place in COLUMN 1 of a
C fixed-format source -- the shape that used to be lexed as ordinary source
C (the `#` read as column 6, `fined(_OPENMP)`).
C
C `HAS` for the guarded bodies is what separates "carried through" from
C "evaluated": the removed evaluator dropped a decidable group outright, so the
C body under `#ifdef SOME_UNDEFINED_MACRO` -- which names an undefined
C function -- would be gone.  It is text, not behaviour: under an undefined
C macro the C++ preprocessor discards it either way, so nothing observable
C distinguishes the two.  The undecidable `#if SOME_MACRO > 1` cannot be
C decided at all; keeping its literal condition is the contract.
      INTEGER FUNCTION CPPGUARD(N)
#if defined(_OPENMP)
      USE OMP_LIB
#endif
      IMPLICIT NONE
      INTEGER CPPGUARD, N
      N = N + 1
#ifdef SOME_UNDEFINED_MACRO
      N = NO_SUCH_FUNCTION(N)
#endif
      CPPGUARD = 1
#if defined(_OPENMP)
      CPPGUARD = OMP_GET_NUM_THREADS()
#endif
#if SOME_MACRO > 1
      N = 2
#endif
      CPPGUARD = CPPGUARD + N
      END
