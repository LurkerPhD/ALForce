PROGRAM gap_read_1x_skip_all_specs_variant
! Discriminating variant for the 1X skip fix: X-editing BETWEEN data specs
! must skip the record only for the immediately-following data edit
! descriptor, not for the first spec of the record.  (2A1,1X,2A1) on the
! record "AA BB" must yield A(0..3) = "AABB".  A proxy fix that applies the
! X-skip only at the first data item (or item_index==0) reads A(2) as the
! blank from the 1X position and FAILs.
  CHARACTER(1) :: A(0:3)
  INTEGER :: IOCHK
  A = '0'
  OPEN(UNIT=10, FILE='gap_tmp.txt', STATUS='REPLACE', ACTION='READWRITE')
  WRITE(10,104) 'A','A','B','B'
  REWIND(10)
  A = '0'
  READ(10,104, IOSTAT=IOCHK) A(0), A(1), A(2), A(3)
  CLOSE(10, STATUS='DELETE')
  IF (IOCHK /= 0) THEN
     WRITE(*,*) 'READ ERROR IOSTAT=', IOCHK
  ELSE IF (A(0) == 'A' .AND. A(1) == 'A' .AND. A(2) == 'B' .AND. A(3) == 'B') THEN
     WRITE(*,*) 'PASS: A(0..3) = AABB'
  ELSE
     WRITE(*,*) 'FAIL: A(0..3) = ', A(0), A(1), A(2), A(3)
  ENDIF
104 FORMAT(2A1,1X,2A1)
END PROGRAM
