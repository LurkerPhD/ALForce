C gap_alg01_2/alg01_nocm.f — no-COMMON unit must not emit project COMMON decls
C CHECK: NOT HAS #include "common_blocks.h"
C
C Source: benchmarks/NASTRAN-95/source/mis/alg01.f
C Prod cycle: mis/alg01   Failure: DIFF D10-01-1A (4 diffs, retried 3x)
C
C Investigation (extract-edd-gap, 2026-08-05):
C   * alg01.f has NO COMMON statements, but in a MULTI-FILE conversion its
C     generated .cpp #includes "common_blocks.h" and therefore declares
C     all 387 project COMMON symbols (blank_, ud3prt_, ...).
C   * Root cause: LowerToCppIRPass (src/passes/lower_to_cppir.py, since
C     d0574362 "fix: common_5") adds the include whenever the GLOBAL
C     ctx.common_blocks_ir is non-empty — the variable is named
C     local_commons_all but reads project-wide state, not this file's
C     COMMON blocks.  A unit that declares no COMMON must not emit
C     project-wide COMMON storage declarations.
C   * Impact on NASTRAN: since d841abb4 "fix: gap_alg29" (weak ->
C     __attribute__((common))), those stray declarations are ELF common
C     symbols participating in linker merging; they shift .bss layout of
C     the mixed binary.  The complex-eigensolver test D10-01-1A reads
C     uninitialized memory (CEAD noise at 1e-18 level on EPOINT 1020),
C     so its DIFF verdict flips non-deterministically with layout
C     (measured over 30+ full-suite runs: alg01=.f 0/7 FAIL; alg01=.cpp
C     layouts 1/5..4/5 FAIL; same binary 0/5..3/3 FAIL across batches).
C     The alg01 cycle's 3/3 FAIL was a layout/environment hit, not an
C     ALG01 arithmetic error (independent Fortran-vs-C++ harness is
C     bit-identical on every code path).
C
C This test pins the deterministic translation defect: a COMMON-free
C unit converted together with COMMON-bearing units must not include
C common_blocks.h.  Current deepf2c FAILs the assertion below; a
C per-file COMMON include (file's own COMMON blocks, not the global
C ctx.common_blocks_ir) fixes it.
      SUBROUTINE ALG01_NOCM (XDATA,YDATA,NDATA,XIN,YOUT,SLOPE,NXY,
     1                       NTYPE,NWOT)
      REAL      M
      DIMENSION XDATA(2),YDATA(2),XIN(1),YOUT(1),SLOPE(1),A(21),B(21),
     1          D(21),M(21)
      IF (NTYPE.EQ.1.OR.NDATA.LT.3) GO TO 210
      A(1)=1.0
      B(1)=0.0
      D(1)=0.0
      N=NDATA-1
      DO 110 I=2,N
      A(I)=(XDATA(I+1)-XDATA(I-1))/3.0-(XDATA(I)-XDATA(I-1))*B(I-1)/(6.0
     1*A(I-1))
      B(I)=(XDATA(I+1)-XDATA(I))/6.0
 110  D(I)=(YDATA(I+1)-YDATA(I))/(XDATA(I+1)-XDATA(I))-(YDATA(I)-YDATA(I
     1-1))/(XDATA(I)-XDATA(I-1))-(XDATA(I)-XDATA(I-1))*D(I-1)/(6.0*A(I-1
     2))
      A(NDATA)=0.0
      B(NDATA)=1.0
      D(NDATA)=0.0
      M(NDATA)=A(NDATA)*D(N)/(A(NDATA)*B(N)-A(N)*B(NDATA))
      DO 120 II=2,NDATA
      I=NDATA+1-II
 120  M(I)=(D(I)-B(I)*M(I+1))/A(I)
      J=2
      DO 200 I=1,NXY
      IF (XIN(I).LT.XDATA(1)) GO TO 170
      IF (XIN(I).GT.XDATA(NDATA)) GO TO 180
 130  IF (XIN(I).LE.XDATA(J)) GO TO 140
      J=J+1
      GO TO 130
 140  DX=XDATA(J)-XDATA(J-1)
      YOUT(I)=M(J-1)/(6.0*DX)*(XDATA(J)-XIN(I))**3+M(J)/(6.0*DX)*(XIN(I)
     1-XDATA(J-1))**3+(XDATA(J)-XIN(I))*(YDATA(J-1)/DX-M(J-1)/6.0*DX)+(X
     2IN(I)-XDATA(J-1))*(YDATA(J)/DX-M(J)/6.0*DX)
      IF (NWOT.NE.0) SLOPE(I)=(-M(J-1)*(XDATA(J)-XIN(I))**2/2.0+M(J)*(X
     1IN(I)-XDATA(J-1))**2/2.0+YDATA(J)-YDATA(J-1))/DX-(M(J)-M(J-1))/6.
     20*DX
      GO TO 200
 170  JP=1
      KP=2
      GO TO 190
 180  JP=NDATA
      KP=N
 190  YPRIME=(YDATA(KP)-YDATA(JP))/(XDATA(KP)-XDATA(JP))-M(KP)/6.0*(XDAT
     1A(KP)-XDATA(JP))
      IF (NWOT.NE.1) YOUT(I)=YDATA(JP)+(XIN(I)-XDATA(JP))*YPRIME
      IF (NWOT.NE.0) SLOPE(I)=YPRIME
 200  CONTINUE
      RETURN
 210  RETURN
      END
