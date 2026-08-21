C write_l1m.f — 对应 MYSTRAN WRITE_L1M: FILE_OPEN('WRITE_STIME') 后写 3 个
C SEQUENTIAL UNFORMATTED record, 再 FILE_CLOSE。本文件被 deepf2c 转换:
C   WRITE(22) 111 → f2c::write(22).unformatted(), 111
C   CALL FILE_CLOSE → f2c::close(22)  (file_close.f 同时转换)
C FILE_OPEN_IT 保留 Fortran (file_io.f 不转换), 模拟 FILE_OPEN 打开文件
C 并写 STIME 时间戳 record。
      SUBROUTINE WRITE_L1M
      INTEGER U
      U = 22
      CALL FILE_OPEN_IT ( U )
      WRITE(22) 111
      WRITE(22) 222
      WRITE(22) 333
      CALL FILE_CLOSE ( U )
      RETURN
      END
