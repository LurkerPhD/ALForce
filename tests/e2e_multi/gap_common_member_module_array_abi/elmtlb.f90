SUBROUTINE elmtlb_cut(opt)
  USE model_stuf, ONLY : me, ke
  IMPLICIT NONE
  CHARACTER(1), INTENT(IN) :: opt(6)
  REAL(8) :: d(3,3)
  INTEGER :: i, j
  IF (opt(1) == 'Y') THEN
    CALL matget(me, 6, 6, 1, 1, 3, 3, d)
    d = d + 1.0
    CALL matput(d, 6, 6, 1, 1, 3, 3, me)
    DO i = 1, 6
      DO j = 1, 6
        me(i,j) = me(i,j) + 1.0
      END DO
    END DO
  ENDIF
  IF (opt(4) == 'Y') THEN
    CALL matget(ke, 6, 6, 1, 1, 3, 3, d)
    d = d + 1.0
    CALL matput(d, 6, 6, 1, 1, 3, 3, ke)
    DO i = 1, 6
      DO j = 1, 6
        ke(i,j) = ke(i,j) + 1.0
      END DO
    END DO
  ENDIF
  RETURN
END SUBROUTINE elmtlb_cut
