C     Test: EXTERNAL INTEGER function result used as argument
C     ALForce should use INTEGER type for temp variable,
C     not implicit REAL type (name starts with A-H)
      EXTERNAL CFRUNC
      INTEGER CFRUNC
      EXTERNAL CDIV
      INTEGER CDIV
      INTEGER X
      X = CDIV(CFRUNC(5), 3)
      PRINT *, X
      END
