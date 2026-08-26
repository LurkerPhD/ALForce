C gap_open_fortran_write_overwrite_variant — discriminating variant:
C the converted routine REWINDs after its first WRITE, so the Fortran
C driver's WRITE must continue from BOF.  A proxy fix that only
C re-registers the Fortran connection with APPEND semantics (or fails to
C publish the REWIND) appends the Fortran line after the C++ line →
C read-back differs from pure Fortran.
C
C Pure Fortran run:    file = "BBBB" (BOF overwrite) — stdout one line
C Mixed (C++) run:     same, when the REWIND is synced to the runtime
C Proxy (append) run:  file = "AAAAAAAAAA" + "BBBB" — DIFF
      PROGRAM GAP_OPEN_FORTRAN_WRITE_OVERWRITE_VARIANT
      CHARACTER*80 LINE
      INTEGER IOS
C --- remove any stale output file so STATUS='NEW' succeeds ---
      OPEN(10, FILE='gap_variant_out.txt', STATUS='OLD', IOSTAT=IOS,
     &     ERR=100)
      CLOSE(10, STATUS='DELETE')
  100 CONTINUE
C --- converted C++ routine opens unit 8, writes a line, REWINDs ---
      CALL OPEN_WRITE_FILE
C --- Fortran side must continue from BOF (the REWIND position) ---
      WRITE(8, '(A)') 'BBBB'
      CLOSE(8)
C --- read the file back and print its contents ---
      OPEN(9, FILE='gap_variant_out.txt', STATUS='OLD')
      DO I = 1, 10
         READ(9, '(A)', END=200) LINE
         PRINT '(A)', TRIM(LINE)
      ENDDO
  200 CONTINUE
      CLOSE(9)
      END
