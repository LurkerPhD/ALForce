C gap_slice_1d_open_end — 1-D OPEN-ENDED section write: A(4:) = 2.
C Round-12 F4: the substring path collapsed an omitted upper bound to lo
C (A(4:) → range{4,4}), writing only element 4.  gfortran writes elements
C 4..10.
      PROGRAM SLICE_1D_OPEN
      INTEGER A(10), I
      A = 0
      A(4:) = 2
      WRITE(*,*) (A(I), I = 1, 10)
      END
