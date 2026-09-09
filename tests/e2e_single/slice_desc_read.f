C gap_slice_desc_read — 1-D DESCENDING strided section read: A(9:1:-2).
C Round-12 F1: arr::slice_stride only rolled ascending — for a negative step
C the walk loop never ran and returned zero-filled elements (printed
C 0 0 0 0 0 instead of gfortran's 90 70 50 30 10).  A wrong-direction legal
C empty section (A(1:9:-2)) must also not crash.
      PROGRAM SLICE_DESC_READ
      INTEGER A(9), I
      A = (/ (I*10, I = 1, 9) /)
      WRITE(*,*) A(9:1:-2)
      WRITE(*,*) A(1:9:-2), 999
      END
