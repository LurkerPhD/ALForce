C gap_io_list_call_hidden_len — Fortran-only stub for IFUN.
C Kept OUT of f2c_convert.txt so deepf2c sees the call as external and must
C build the fallback forward declaration from its own call-site count; the
C native Fortran object provides the symbol to both executables.
C
C The CHARACTER dummy is what makes the declaration observable, and LEN(S)
C makes it OBSERVABLE BY VALUE: the caller must push the hidden string length
C after the CHARACTER argument, and the stub reads it.  A call site that
C omits the slot (the pre-fix behaviour for an I/O-statement call) makes LEN
C return garbage and the two executables disagree — so this fixture checks
C the hidden length's VALUE, not merely that a slot exists.
C
C NO I/O HERE ON PURPOSE.  An earlier version printed from inside this
C function and hung gfortran's reference executable: a function referenced in
C an I/O statement's item list must not itself do I/O on the unit that
C statement is using (F2018 12.6.2.2 — "recursive I/O"), and the inner
C PRINT * targets the same unit 6 as the caller's PRINT.  The standard makes
C it a prohibited use; gfortran deadlocks, which looked exactly like a hang
C in the C++ build until the pure-Fortran reference was run on its own.
      INTEGER FUNCTION IFUN(S, K)
      CHARACTER*4 S
      INTEGER K
      IFUN = K * 100 + LEN(S)
      RETURN
      END
