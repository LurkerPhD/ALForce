C     gap_overlapping_section_assign — a section assignment whose source and
C     destination OVERLAP must behave as if the source were copied first.
C
C     Fortran intrinsic assignment is defined as though the right-hand side
C     were fully evaluated before any element of the left-hand side is
C     stored, so overlapping sections are legal and well defined:
C
C         A(2:6) = A(1:5)
C
C     For     A = [10 20 30 40 50 60 70 80]
C     gives   A = [10 10 20 30 40 50 70 80]
C
C     alforce lowers this to a plain forward element walk
C     (``range_proxy::operator=(const range_proxy&)``):
C
C         int n = min(src._count, _count);
C         for (int i = 0; i < n; i++) _start[i*_stride] = src._start[i*src._stride];
C
C     With ``_stride == 1`` that writes A[1] = A[0], A[2] = A[1], ... —
C     every store lands on the element the next iteration still has to
C     read, so the source is destroyed as it is consumed and the whole
C     destination collapses to the first element:
C
C     Fortran: 10 10 20 30 40 50 70 80
C     alforce: 10 10 10 10 10 10 70 80      (this test FAILs)
C
C     The reverse direction (destination behind source) is equally wrong:
C     correct [20 30 40 50 60 60 70 80], produced [20 30 40 50 60 60 ...]
C     in the same collapsing way.  Both directions, and a whole-column
C     2-D overlap, are printed here so a fix must handle all of them.
C
C     The same collapse is present at origin/master; it is NOT introduced
C     by the memcpy fast path (that path only fires when both strides are
C     1, where the element loop had identical semantics) — but the memcpy
C     would preserve it just as well, so a fix must restore the temporary
C     semantics on both paths.
      PROGRAM GAP_OVERLAP_SEC
      INTEGER A(8), B(3,4), I, J
C     --- destination AHEAD of source, unit stride ---
      DO 10 I = 1, 8
        A(I) = I * 10
   10 CONTINUE
      A(2:6) = A(1:5)
      WRITE (*, 900) (A(I), I = 1, 8)
C     --- destination BEHIND source, unit stride ---
      DO 20 I = 1, 8
        A(I) = I * 10
   20 CONTINUE
      A(1:5) = A(2:6)
      WRITE (*, 900) (A(I), I = 1, 8)
C     --- 2-D: whole columns overlap, destination column ahead ---
      DO 50 J = 1, 4
        DO 40 I = 1, 3
          B(I,J) = I + J * 10
   40   CONTINUE
   50 CONTINUE
      B(1:3,2:4) = B(1:3,1:3)
      DO 70 J = 1, 4
        WRITE (*, 900) (B(I,J), I = 1, 3)
   70 CONTINUE
C     --- whole-array self copy (degenerate overlap: identical range) ---
      DO 80 I = 1, 8
        A(I) = I * 10
   80 CONTINUE
      A(1:8) = A(1:8)
      WRITE (*, 900) (A(I), I = 1, 8)
  900 FORMAT (20I5)
      END
