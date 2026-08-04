C gap_algan.f — source: benchmarks/NASTRAN-95/source/mis/algan.f
C production cycle: mis/algan.f   failure: DIFF (T16-01-1A)
C Fortran:   PASS (compiles and runs, prints reference values)
C deepf2c:   FAIL (DIFF)
C
C Root cause: step2_preproc._join_fixed_format joins a continuation line
C inside an open Hollerith constant WITHOUT preserving the column-72
C filler space of the starting physical line (fill flag only checks
C string context, not Hollerith context).  gfortran (F77 standard) counts
C the full cols 7-72 character stream of the starting line: "NUMBER"(6)
C + col-72 space(1) + "OF STATIONS"(11) = "NUMBER OF STATIONS" (18 chars).
C deepf2c instead joins "NUMBER"(6) + "OF STATIONS,"(12) =
C "NUMBEROF STATIONS," — the missing col-72 space shifts the count and
C swallows the comma.  The FORMAT line below is laid out so that
C "18HNUMBER" ends at column 71 (col 72 empty), reproducing the exact
C layout of algan.f statement 140.
      PROGRAM GAP_ALGAN
      WRITE(6,140) 5, 7
  140 FORMAT (10X,24HNUMBER OF STREAMSURFACES,6X,1H=,I3, /10X,18HNUMBER
     1OF STATIONS,12X,1H=,I3)
      END
