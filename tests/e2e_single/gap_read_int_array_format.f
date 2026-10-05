C gap_read_int_array_format.f - source: benchmarks/NASTRAN-95/source/mds/exfort.f
C production cycle: baseline (mixed build)  failure: BUILD_FAIL
C
C Root cause: READ statements using an INTEGER array as the format
C specifier (NASTRAN EXIO idiom: Hollerith-packed format characters in
C integer array FRMT(10), then READ (U,FRMT,ERR=...) BUF and
C READ (U,FRMT) (BUF(4*I-3),DBUF(2*I),I=1,N)).  Fortran allows an
C integer array as the format argument of READ.
C alforce lowering emits f2c::read(u, frmt) with frmt of type
C f2c::arr<f2c_integer,N>, but the runtime io.h f2c::read only has the
C (int, const char*) and (int) overloads -- the integer-array
C (Hollerith) format overload is missing -> g++ compile failure.
C write.h already provides arr<f2c_integer,N> / arr<f2c_real,N> /
C arr<f2c::fstring<M>,N> format overloads (the WRITE side is symmetric
C and was fixed), the READ side is missing.
C Reproduces production exfort.cpp:87 / exfort.cpp:106 verbatim.
C
C Fortran:   passes (gfortran/ifort, i4/i8: compiles and runs, prints READ-OK)
C alforce:   fails (generated C++ fails to compile: no matching function
C            for call to 'read(f2c_integer&, f2c::arr<int, 1>&)')
      PROGRAM GAP_READ_INT_ARRAY_FORMAT
      INTEGER FRMT(10), BUF(10)
      DOUBLE PRECISION DBUF(10)
      INTEGER N, I
C     Integer-array format specifier (Hollerith packed):
C     '(I4,1X,F6.2,I4,1X,F6.2)' packed into 6 integers (24 bytes,
C     last byte is a blank), the rest are blank integers
      DATA FRMT / 4H(I4,, 4H1X,F, 4H6.2,, 4HI4,1, 4HX,F6, 4H.2) ,
     &            4*4H    /
      N = 2
      OPEN (7, STATUS='SCRATCH')
      WRITE (7, '(A)') '  11  22.00  33  44.00'
      REWIND (7)
C     exfort.f:29  READ (U,FRMT,ERR=35) BUF  same shape (exfort.cpp:87)
      READ (7, FRMT, ERR=999) BUF(1)
      REWIND (7)
C     exfort.f:41  READ (U,FRMT) (BUF(4*I-3),DBUF(2*I),I=1,N) same shape
C     (exfort.cpp:106)
      READ (7, FRMT, ERR=999) (BUF(4*I-3),DBUF(2*I),I=1,N)
      CLOSE (7)
      IF (BUF(1) .EQ. 11 .AND. BUF(5) .EQ. 33) THEN
        PRINT *, 'READ-OK'
      ELSE
        PRINT *, 'READ-FAIL', BUF(1), BUF(5)
      END IF
      STOP
  999 CONTINUE
      PRINT *, 'READ-ERR'
      END
