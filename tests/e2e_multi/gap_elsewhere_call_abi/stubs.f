C gap_elsewhere_call_abi — Fortran-only stub for IFUN.
C Outside f2c_convert.txt on purpose: the callee stays undefined so deepf2c
C builds the fallback declaration from its own call-site slot count, which is
C the value under test.  LEN(S) returns the hidden string length the caller
C must push, so a missing or wrong length shows up in the printed output.
C No I/O here (a function referenced by the caller's PRINT list must not do
C I/O on the same unit — recursive I/O; gfortran deadlocks on it).
      INTEGER FUNCTION IFUN(S, K)
      CHARACTER*5 S
      INTEGER K
      IFUN = K * 100 + LEN(S)
      RETURN
      END
