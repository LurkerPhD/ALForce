      PROGRAM GAP_CLOCAL_MAIN
C     Declares /BLANK/ with member BOV.  RAZZ is a LOCAL variable
C     (implicitly typed REAL) whose name collides with the /BLANK/
C     member RAZZ declared by helper.f.
C
C     Bug: the cross-file merged /BLANK/ layout contains RAZZ (from
C     helper.f), so lowering wrongly binds main.f's LOCAL RAZZ into
C     /BLANK/ storage.  After FILL overwrites the shared RAZZ slot,
C     reading the local RAZZ sees the common value instead.
      COMMON /BLANK/ BOV
      RAZZ = 2.5
      CALL FILL
      WRITE(6, *) RAZZ
      STOP
      END
