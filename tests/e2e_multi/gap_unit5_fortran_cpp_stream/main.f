C gap_unit5_fortran_cpp_stream — Fortran main opens unit 5, converted C++
C subroutine reads it, Fortran main reads it again.  Cross-language unit-5
C stream offset mismatch.
C
C Source of gap: NASTRAN-95 mixed build (ffhelp cycle, DIFF D01-04-1A).
C   ffread.f is converted to C++ (ffread.cpp).  ffread reads unit 5 via
C   f2c's UnitManager.  unit_manager.h _sync_fortran_stdin() detects that
C   the gfortran runtime has OPEN(5,FILE='<input>.inp') and adopts the file
C   with open_unit(5,...) — a SECOND, independent FILE* whose offset starts
C   at 0.  The gfortran runtime's own unit-5 stream is never advanced by the
C   C++ ffread (it is now read exclusively from the C++ side), so when a
C   Fortran subroutine (INPUT module) later does READ(5,...) on the same
C   unit, gfortran's stream is still at the file start → it reads the first
C   card again ("Bad value during integer read" when the first card is not
C   numeric) or wrong data.
C
C This minimal case reproduces the exact mixed structure: Fortran main
C (not converted) opens unit 5 on a real file; the converted subroutine
C (reader.f → reader.cpp) reads unit 5 first; the Fortran main reads unit 5
C again.  All-Fortran build: READER consumes line 1, main reads line 2.
C Mixed build: C++ READER consumes line 1 on its own FILE*, gfortran's
C stream stays at offset 0, main reads line 1 again → duplicate line.
C
C Prod cycle: ffhelp   FAIL: DIFF (D01-04-1A, output truncated at 718/1043
C             lines, "Fortran runtime error: Bad value during integer read")
C Fortran:  PASS (reads data.txt sequentially via unit 5)
C deepf2c:  FAIL (C++ READ(5) uses an independent FILE* → Fortran READ(5)
C             reads the wrong record)
      PROGRAM GAPU5S
      CHARACTER*80 B1, B2
      OPEN(UNIT=5, FILE='data/gap_unit5_fortran_cpp_stream/data.txt',
     &     STATUS='OLD')
      CALL READER(B1)
      READ(5,'(A80)') B2
      CLOSE(5)
      PRINT *, 'B1=[', TRIM(B1), ']'
      PRINT *, 'B2=[', TRIM(B2), ']'
      IF (B1(1:5).EQ.'line1' .AND. B2(1:5).EQ.'line2') THEN
        PRINT *, 'PASS: unit5 stream offset shared'
      ELSE
        PRINT *, 'FAIL: unit5 stream offset diverged'
      END IF
      END
