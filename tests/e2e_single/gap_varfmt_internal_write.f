C gap_varfmt_internal_write.f - variable-format TFORM internal WRITE
C Source: benchmarks/NASTRAN-95/source/mds/forwrt.f
C   FORWRT (label_800) builds a dynamic TFORM string via internal WRITE:
C       WRITE ( TFORM, 906 ) PFACT, IMULT, FORM(ITYPE), IFIELD, IDEC
C   906 FORMAT('(',A2,I2,A1,I2,'.',I2,')')
C   then writes data with it:
C       WRITE( LINE(ICOL:LAST), TFORM ) (DATA(KK),KK=NCNT,NEND)
C   I2 right-justification embeds spaces in the runtime format string,
C   e.g. "(1P 3E12. 4)"  (space between '.' and '4').
C   gfortran ignores those spaces (E12.4), but the C++ runtime
C   fortran_format_to_printf() parses E width/digits with a digit
C   scan that stops at the space -> digits become 0 -> defaults
C   (w=12,d=6) instead of the true 12.4; the stray '4' is then
C   re-parsed as a repeat count and dropped.
C Prod cycle: forwrt (mds)  Failure: DIFF (D01-01-1A, 21 diffs)
C Fortran:   PASS
C alforce:   FAIL (DIFF - wrong floating field width/digits)
      PROGRAM GAP_VARFMT_INTERNAL
      CHARACTER*40 LINE, TFORM
      CHARACTER*2 PFACT
      REAL X(3)
      DATA X / 1.5, -2.5, 3.0 /
      LINE = ' '
      TFORM = ' '
      PFACT = '1P'
      WRITE(TFORM, 906) PFACT, 3, 'E', 12, 4
  906 FORMAT('(',A2,I2,A1,I2,'.',I2,')')
      WRITE(LINE, TFORM) (X(I), I = 1, 3)
      WRITE(*,'(A40)') LINE
      END
