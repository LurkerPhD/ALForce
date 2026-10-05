C gap_hollerith_data_blank — Hollerith DATA constant with a blank between the
C digit count and the H descriptor is mis-tokenized as an undeclared
C identifier
C Source: benchmarks/NASTRAN-95/source/mis/rcovui.f
C   DATA    NAME  / 4 HRCOV, 4HUI   /
C Prod cycle: baseline (mis/rcovui)  Failure: BUILD_FAIL
C   rcovui.cpp:189:15: error: 'hrcov' was not declared in this scope
C     name(2) = hrcov;
C
C Root cause: the lexer recognizes a Hollerith constant only when the H
C immediately follows the digit count (<digits>H<chars>).  gfortran treats
C blanks as insignificant here, so `4 HRCOV` is the Hollerith constant
C "RCOV" (same as 4HRCOV).  alforce instead tokenizes `4` as an INTEGER
C literal and `HRCOV` as an identifier; the DATA lowering then emits
C   name(1) = 4;
C   name(2) = hrcov;
C   name(3) = f2c::hollerith<f2c_integer>("UI  ");
C and g++ rejects the undeclared identifier hrcov.
C
C Expected Fortran output: " RCOVUI  " then "OK" (NAME(1)='RCOV',
C NAME(2)='UI'); the C++ translation fails to compile.
      PROGRAM GAP_HOLLERITH_DATA_BLANK
      INTEGER NAME(2), CHK1, CHK2
      DATA    NAME  / 4 HRCOV, 4HUI   /
      DATA    CHK1  / 4HRCOV /
      DATA    CHK2  / 4HUI   /
      WRITE(*,'(1X,A4,A4)') NAME(1), NAME(2)
      IF (NAME(1) .EQ. CHK1 .AND. NAME(2) .EQ. CHK2) THEN
         WRITE(*,*) 'OK'
      ELSE
         WRITE(*,*) 'FAIL'
      END IF
      END
