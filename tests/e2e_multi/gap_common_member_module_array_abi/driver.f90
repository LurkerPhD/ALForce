PROGRAM driver
  USE model_stuf, ONLY : me, ke
  IMPLICIT NONE
  CHARACTER(1) :: opt(6)
  CALL BANDIT_X
  ALLOCATE(me(6,6))
  ALLOCATE(ke(6,6))
  me = 1.0
  ke = 1.0
  opt(1) = 'Y'
  opt(4) = 'Y'
  CALL elmtlb_cut(opt)
  PRINT *, 'me(1,1)=', me(1,1), 'ke(1,1)=', ke(1,1)
END PROGRAM driver
