C gap_dsmsg — INCLUDE'd PARAMETER constants are inlined into array
C dimensions but NOT substituted in DO-loop bounds of a second consumer
C unit, and an EQUIVALENCE of a COMMON member named after a Fortran
C intrinsic (IEOR) references the raw name — the generated .cpp fails to
C compile
C Source: benchmarks/NASTRAN-95/source/mds/dsmsg.f + mds/DSIOF.COM
C Prod cycle: baseline (dschk)  Failure: BUILD_FAIL
C   dsmsg.cpp:380:22: error: 'maxfcb' was not declared in this scope;
C                        did you mean 'mdsfcb'?
C   dsmsg.cpp:398:22: error: 'maxpri' was not declared in this scope
C   dsmsg.cpp:93:103: error: 'ieor' was not declared in this scope;
C                      did you mean 'ieor_'?
C
C Root cause (two defects, both needing the shared-INCLUDE context):
C   1) PARAMETER statements arriving through a .COM that several units
C      INCLUDE are expanded at some use sites (array extents -> 80/89)
C      but left as raw names at others (DO-loop trip bounds), and the
C      file-level PARAMETER variable declarations are emitted only for
C      the first consuming unit — every later unit references undeclared
C      maxfcb/maxpri (dsgnwr, dsmsg, dsnmdd, geturn, gnfiat, qopen all
C      INCLUDE DSIOF.COM in the PASS set).
C   2) EQUIVALENCE of COMMON member IEOR (intrinsic name -> cpp_name
C      ieor_) emits the raw '&ieor' (same rename gap as mis/dschk).
C
C e2e semantics: sets IFLPOS(1,1)=IFLAG then fills IFLPOS(1,I)=I for
C I=1..MAXFCB via the INCLUDE'd PARAMETER bound; driver prints 1 89.
C Current pipeline: g++ rejects subs.cpp (ieor) and subs2.cpp (maxfcb).
      SUBROUTINE GAPDSMSG ( IFLAG )
      INCLUDE 'DSIOF.COM'
      COMMON / DSIO   / MSSOFT
      INCLUDE 'GINOX.COM'
      INCLUDE 'XNSTRN.COM'
      COMMON / DDIOSV / IFLPOS(2,MAXPRI)
      INTEGER GINO(52)
      EQUIVALENCE ( IEOR, GINO(1) )
      IFLPOS(1,1) = IFLAG
      DO 7772 I = 1, MAXFCB
      IFLPOS(1,I) = I
 7772 CONTINUE
      RETURN
      END
