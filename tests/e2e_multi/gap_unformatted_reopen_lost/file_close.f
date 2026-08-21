C file_close.f — 对应 MYSTRAN FILE_CLOSE (转 C++ → f2c::close)。
C 关闭 unit 后 C++ UnitManager 标记 is_open=false 且 _sync_attempted_units
C 缓存该 unit; 再次 Fortran 打开同一 unit 后, f2c::write 的 get_fp 返回
C nullptr → record 静默丢失。
      SUBROUTINE FILE_CLOSE ( U )
      INTEGER U
      CLOSE ( U, STATUS='KEEP' )
      RETURN
      END
