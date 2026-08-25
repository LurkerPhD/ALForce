C gap_open_fstring_view_arg_variant.f — 判别变体
C 判别: 只给 open_builder::file() 补 fstring_view 重载、而不给
C       status() 补的代理修法 (FILE= 在前, 先修 file 会掩盖 status
C       缺口)。 本变体把 FILE= 与 STATUS= 各自独立来自
C       CHARACTER*(*) 假参数, 两个重载都必须存在才能通过。
      SUBROUTINE OPEN_FILE_ONLY(UNIT, FNAME)
      INTEGER UNIT, IOCHK
      CHARACTER*(*) FNAME
      OPEN(UNIT, FILE=FNAME, IOSTAT=IOCHK)
      WRITE(*,*) 'iochk=', IOCHK
      CLOSE(UNIT)
      END

      SUBROUTINE OPEN_STATUS_ONLY(UNIT, FST)
      INTEGER UNIT, IOCHK
      CHARACTER*(*) FST
      OPEN(UNIT, FILE='gap_fsv_variant.txt', STATUS=FST, IOSTAT=IOCHK)
      WRITE(*,*) 'iochk=', IOCHK
      CLOSE(UNIT)
      END

      PROGRAM MAIN
      CALL OPEN_FILE_ONLY(10, 'gap_fsv_file_only.txt')
      CALL OPEN_STATUS_ONLY(11, 'REPLACE')
      END
