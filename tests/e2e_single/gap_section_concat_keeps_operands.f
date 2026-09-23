      PROGRAM P
C     Every operand of a CHARACTER concatenation must survive.
C     RFDIR(1:N) // SEP // TAIL must keep the separator; a section
C     proxy that swallows the next operand yields 'rfDISP6' where the
C     source spells 'rf/DISP6'.  NASTRAN's RFOPEN builds the rigid-
C     format path exactly this way (RFDIR(1:LENR)//pthsep//MB6), so a
C     dropped separator makes the file unfindable and the job stops at
C     'RFOPEN CAN NOT OPEN'.
      CHARACTER*80 RFDIR
      CHARACTER*20 GOT
      CHARACTER*6  MB6
      CHARACTER*1  SEP
      COMMON /PTHBLK/ SEP
      RFDIR = '/a/b/rf'
      SEP   = '/'
      MB6   = 'DISP6'
C     (a) section // COMMON CHARACTER*1 // tail
      GOT = RFDIR(1:6) // SEP // MB6
      WRITE (*,'(1H[,A,1H])') GOT
C     (b) section // local CHARACTER*1 literal // tail
      GOT = RFDIR(1:6) // '/' // MB6
      WRITE (*,'(1H[,A,1H])') GOT
C     (c) section // tail (two operands)
      GOT = RFDIR(1:6) // MB6
      WRITE (*,'(1H[,A,1H])') GOT
      END
