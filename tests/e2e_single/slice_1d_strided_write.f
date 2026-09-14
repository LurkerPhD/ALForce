C gap_slice_1d_strided_write — 1-D STRIDED section write: A(1:9:2)=1 and the
C descending A(9:1:-2)=7.  Round-12 F3: the substring/slice write path dropped
C the step entirely — emitted a.slice(range{1,9}) = 1 which broadcast 1 to ALL
C 9 elements (the contiguous slice_proxy has no step).  gfortran writes only
C the strided positions: 1 0 1 0 1 0 1 0 1 0.
      PROGRAM SLICE_1D_STRIDED
      INTEGER A(10), I
      A = 0
      A(1:9:2) = 1
      WRITE(*,*) (A(I), I = 1, 10)
      A = 0
      A(9:1:-2) = 7
      WRITE(*,*) (A(I), I = 1, 10)
      END
