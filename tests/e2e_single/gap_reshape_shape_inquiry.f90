! RESHAPE with SHAPE() inquiry function call as the shape argument
! (e.g. ROWS = RESHAPE((/ ... /), SHAPE(ROWS)) from MITC_TRANSFORM_B)
PROGRAM GAP_RESHAPE_SHAPE_INQUIRY
  IMPLICIT NONE
  INTEGER :: ROWS(3,3)

  ROWS = RESHAPE((/ 1, 4, 6, 4, 2, 5, 6, 5, 3 /), SHAPE(ROWS))

  ! column-major fill of 3x3: col1=(1,4,6) col2=(4,2,5) col3=(6,5,3)
  IF (ROWS(1,1) == 1 .AND. ROWS(2,1) == 4 .AND. ROWS(3,1) == 6 .AND. &
      ROWS(1,2) == 4 .AND. ROWS(2,2) == 2 .AND. ROWS(3,2) == 5 .AND. &
      ROWS(1,3) == 6 .AND. ROWS(2,3) == 5 .AND. ROWS(3,3) == 3) THEN
    PRINT *, 'PASS'
  ELSE
    PRINT *, 'FAIL'
  END IF
END PROGRAM GAP_RESHAPE_SHAPE_INQUIRY
