C gap_t_edit_descriptor.f — source: benchmarks/MYSTRAN/Source/UTIL/LINK_MESSAGE.f90 (FORMAT 1096)
C prod cycle: L1A/IS_THIS_A_RESTART   fail: DIFF (Benchmark/EB-AQ3U2S004-GIV.DAT,
C           WRONG SYSTEM TIME STAMP ERROR 908 — .L1M header corrupted)
C
C Root cause: src/runtime/write.h fortran_format_to_printf has no case 'T'
C in its format-descriptor switch, so the Tn (absolute tab-to-column-n)
C edit descriptor is emitted as the literal text "T69" instead of
C positioning the next item at column 69.  Fortran prints
C     "  4/WRITE EIGENVALUE DATA FROM PRIOR LINK" <pads to col 69> "10:56: 2.750"
C while the generated C++ prints
C     "  4/WRITE EIGENVALUE DATA FROM PRIOR LINKT6910:56: 2.750"
C ("T69" literal, timestamp glued to the message).
C
C This is LINK_MESSAGE's 1096 FORMAT from MYSTRAN.  In the production
C failure the mis-rendered LINK_MESSAGE line was also written into the
C .L1M restart file (unit-6 vs fd-6 collision in unit_manager
C _sync_fortran_stdout()), corrupting the STIME header so LINK 5 aborted
C with ERROR 908 and the whole eigenvalue run stopped.
C
C Fortran:   PASS (compiles and runs)
C alforce:   FAIL (DIFF — T69 rendered as literal, no column alignment)
      PROGRAM GAP_T_EDIT_DESCRIPTOR
      WRITE(*,101) 4, 'WRITE EIGENVALUE DATA FROM PRIOR LINK', 10, 56, 2, 750
  101 FORMAT(1X,I2,'/',A,T69,I2,':',I2,':',I2,'.',I3)
      END
