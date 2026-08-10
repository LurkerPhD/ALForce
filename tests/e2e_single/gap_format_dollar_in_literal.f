C gap_format_dollar_in_literal.f — source: benchmarks/NASTRAN-95/source/mis/dbase.f (FORMAT 15)
C prod cycle: dbar (root cause is in dbase.f conversion)   fail: DIFF T01-30-1A
C
C Root cause: write_builder's constructor (src/runtime/write.h) scans the raw
C FORMAT string and treats ANY '$' character as the "suppress trailing
C newline" control ($ is a legacy F77 extension that must appear at the TOP
C level of the FORMAT).  It only skips '$' inside Hollerith constants, but a
C '$' inside a plain string literal (e.g. 'C,N,FORMAT/C,N,BASIC  $') is still
C a normal character in Fortran.  The runtime therefore sets
C advance_val="NO", so the final record of this WRITE is left unterminated
C and the next WRITE splices onto the same line.
C
C In dbase.f the FORMAT is:
C   15 FORMAT (A29,', DATABASE NEW DMAP FORMAT', //5X,'DATABASE   EQEXIN,
C     &       BGPDT,GEOM2,CSTM,O1,O2,O3//C,N,OUTTP/','C,N,FORMAT/C,N,BASIC
C     &       $',/5X,'FIRST 4 FILES ARE FIXED ','IN NAMES AND ORDER, NEXT 3
C     &       FILES CAN BE SELECTED BY USER',/5X,'FIRST EQEXIN FILE MUST BE
C     &       PRESENT, OTHERS CAN BE ','SELECTIVELY OMITTED')
C The '$' inside '...BASIC  $' suppresses the newline after
C '...SELECTIVELY OMITTED', so the next WRITE ('0*** USER INFORMATION
C MESSAGE -') is glued to it in the generated C++.
C
C Minimal repro: a string literal containing '$' suppresses the record
C terminator.  Fortran emits two lines; the C++ emits one spliced line.
C
C Fortran:   PASS (compiles and runs; 2 lines of stdout)
C deepf2c:   FAIL (DIFF — 'BBB' is spliced onto the 'AAA $' line)
      PROGRAM GAP_FMT_DOLLAR
      WRITE(6,10)
   10 FORMAT ('AAA $')
      WRITE(6,20)
   20 FORMAT ('BBB')
      END
