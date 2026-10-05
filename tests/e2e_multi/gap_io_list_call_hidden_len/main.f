C gap_io_list_call_hidden_len — a call that appears ONLY inside an I/O
C statement's item list must still be counted and ABI-classified.
C
C Round-20 audit, group C finding 2, reproduced in this session:
C neither src/hir/call_counts._scan nor CallABIClassifierPass._classify_stmt
C ever looks at HirIoStmt.io_list (or fmt_expr) — both walk a hand-written
C attribute list that omits them.  So the same call is classified in one
C context and silently unclassified in another.
C
C Measured on this exact shape, before the fix:
C   main.h    INTEGER F2C_ABI_PROC(ifun)(void*);        <- 1 slot (the
C                                                        fallback's default
C                                                        when the counter
C                                                        reports nothing)
C   main.cpp  F2C_ABI_PROC(ifun)(f2c_arg(s), f2c_arg(k))  <- 3 slots wanted
C   g++: error: too many arguments to function 'f2c_int32 ifun_(void*)'
C
C Fortran:   PASS (prints the stub's own line and the result)
C alforce:   FAIL (main.cpp does not compile against its own declaration)
C
C The build failure is the LUCKY outcome.  When the I/O list is also the
C ONLY site and the character length is the sole surplus slot, the count
C shrinks to match the call and the build SUCCEEDS — the callee then reads
C a string length the caller never pushed (a hidden misdebug, not an error).
C Both walks must cover the whole statement; the unit tests in
C tests/unit/test_hir_io_list_traversal.py pin the counting and
C classification halves directly.
C
C LEN(S) in the stub makes the hidden length observable BY VALUE (a missing
C slot makes LEN return garbage), which is what the Fortran/C++ output
C comparison below checks — not merely that a slot exists.
C
C NOTE for anyone extending this fixture: the stub must NOT print.  A
C function referenced in an I/O statement's item list may not itself do I/O
C on the unit that statement uses (F2018 12.6.2.2 "recursive I/O"); the
C inner PRINT * targets the same unit 6 as the caller's PRINT, and gfortran
C DEADLOCKS on it.  An earlier revision of this fixture printed from the
C stub and hung the pure-Fortran reference — which reads exactly like a
C hang in the converted build until the reference is run on its own.
      SUBROUTINE GAP_IOLIST
      INTEGER K
      CHARACTER*4 S
      K = 7
      S = 'abcd'
      PRINT *, 'R=', IFUN(S, K)
      RETURN
      END
