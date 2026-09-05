C PERF_REPRO: tight integer-array element copy loop (NASTRAN DSIO pattern).
C Origin: zblpki.f DO 50 KK=1,NWORDS; IBASE(INDEX+KK-1) = A(KK) — copies
C between COMMON integer buffers.  f2c::arr<int,1>::operator() is the #1
C hotspot in the full NASTRAN all-C++ profile (5.32%); this isolates the
C per-access overhead of indexing integer buffers (the _idx compute + the
C owning-sink branch) vs gfortran's plain pointer copy.
C PERF_XFAIL   (known-slow repro: 1-D integer buffer element access.
C              Remove when ratio passes; target <=1.1x.)
      PROGRAM PERF_INTBUF_COPY
      IMPLICIT NONE
      INTEGER I, NITER
      INTEGER IBASE(100), A(100)
C     NITER tuned to ~100ms per binary.
      NITER = 20000000
      DO I = 1, 100
        A(I) = I
        IBASE(I) = 0
      ENDDO
      DO I = 1, NITER
        IBASE(MOD(I,90)+1) = A(MOD(I,90)+1)
      ENDDO
      PRINT *, 'sink =', IBASE(50)
      END
