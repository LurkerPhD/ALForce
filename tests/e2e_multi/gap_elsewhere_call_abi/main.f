C gap_elsewhere_call_abi — a call in an ELSEWHERE branch must get the same
C ABI treatment as the same call in the WHERE body.
C
C Round-21 audit, finding H-2 (reproduced end to end before the fix):
C HirWhere has TWO body fields, `body` and `elsewhere`, and the walks that
C decide the calling convention each spelled out a private field list that had
C `body` but not `elsewhere`.  Measured, this exact shape:
C
C   main.h    (no declaration for IFUN at all — the slot count was 0)
C   main.cpp  F2C_ABI_PROC(ifun)(f2c_arg(s), f2c_arg(k))
C             ^ no hidden CHARACTER length slot, and no declaration to
C               compile against
C
C while the same call one construct earlier in the WHERE body emitted
C `F2C_ABI_PROC(ifun)(void*, void*, void*)` plus the length slot.  The count
C and the classifier shared the gap, so they agreed with each other on a wrong
C convention instead of failing loudly — the silent half of this defect class.
C
C IFUN stays outside the conversion (stubs.f not listed in f2c_convert.txt)
C so the fallback declaration is built from the call-site count: that is the
C value under test.  LEN(S) in the stub makes the hidden length observable by
C VALUE, so the Fortran/C++ output comparison checks the length is right, not
C merely present.
C
C The stub must not do I/O (see gap_io_list_call_hidden_len for why).
      SUBROUTINE GAP_ELSEWHERE
      INTEGER I
      REAL A(6)
      CHARACTER*5 S
      S = 'abcde'
      I = 3
      A(1) = 1.0
      A(2) = 5.0
      A(3) = 2.0
      A(4) = 6.0
      A(5) = 3.0
      A(6) = 7.0
      WHERE (A .GT. 4.0)
         A = A - 100.0
      ELSEWHERE
         A = IFUN(S, I)
      END WHERE
      PRINT *, A
      RETURN
      END
