C gap_fndpnt — host-subroutine code after the first RETURN is mis-attributed
C to the first ENTRY function, so that function's GOTOs reference statement
C labels that only exist in the main function — C++ labels are
C function-scoped and the generated .cpp fails with 'label used but not
C defined'
C Source: benchmarks/NASTRAN-95/source/mis/fndpnt.f
C Prod cycle: baseline (dschk)  Failure: BUILD_FAIL
C   fndpnt.cpp:411:14: error: label 'label_40' used but not defined
C   fndpnt.cpp:417:10: error: label 'label_10' used but not defined
C     (both inside void F2C_ABI_PROC(fndsil); labels 10/40 are defined only
C      inside void F2C_ABI_PROC(fndpnt))
C
C Root cause: in fndpnt.f the host body continues past its RETURN (labels
C 60-120) right up to the ENTRY statement.  deepf2c's ENTRY lowering puts
C that trailing host-body segment at the END of the first ENTRY function,
C while the labels it branches to (10, 40) stay in the main function —
C undefined-label compile errors in the ENTRY function.  Same pattern
C fails in ~6 units of the PASS set (fndpnt, fpont, pretab, q4gmgs, read2,
C sdr1b) after the baseline build gets past mis/dschk.cpp.
C
C e2e semantics: main path sets CVAL = 5; the ENTRY path jumps to host
C label 40 (CVAL = CVAL + 1) then back to label 10 (CVAL = 5), so the
C driver prints 5.  Current pipeline: g++ rejects the generated .cpp.
      SUBROUTINE GAPFNDPNT (IARY, ID)
      DIMENSION IARY(4)
      COMMON /GAPCM/ CVAL
      GO TO 10
   10 CVAL = 5
      RETURN
   40 CVAL = CVAL + 1
      GO TO 10
      ENTRY GAPFNDSIL (IP)
      GO TO 40
      END
      PROGRAM GAPFNDPNT_DRV
      DIMENSION IARY(4)
      COMMON /GAPCM/ CVAL
      CALL GAPFNDPNT (IARY, 0)
      CALL GAPFNDSIL (0)
      WRITE(6,*) CVAL
      END
