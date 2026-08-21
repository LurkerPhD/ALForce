C gap_unformatted_reopen_lost — SEQUENTIAL UNFORMATTED 文件重开后
C C++ 写入静默丢失 (MYSTRAN WRITE_L1M / 103_one_subcase.bdf DIFF)
C
C MYSTRAN 场景: L1M (unit 113) 由 Fortran FILE_OPEN('WRITE_STIME') 打开并
C 写入 STIME 时间戳 record; WRITE_L1M (转 C++) 用 f2c::write 写特征值
C record; FILE_CLOSE (转 C++) 关闭。LINK 4 再次调用 WRITE_L1M 时, Fortran
C FILE_OPEN 以 REPLACE 重新打开 (O_TRUNC), 但 C++ UnitManager 的 get_fp
C 因 unit 已 close 且 _sync_attempted_units 缓存而返回 nullptr →
C f2c::write 全部 record 静默丢失 → READ_L1M (Fortran) 读 EIG_SID 时
C EOF/EOR (ERROR 904/906) → 21 diffs。
C
C 本案例: driver 调 WRITE_L1M 两次 (模拟 LINK 0 + LINK 4), 再 READ_BACK
C (Fortran) 读回校验。
C   - write_l1m.f  (转换): FILE_OPEN_IT + 3 个 WRITE(22) + FILE_CLOSE
C   - file_close.f (转换): CLOSE(U, STATUS='KEEP') → f2c::close
C   - file_io.f    (Fortran): FILE_OPEN_IT (OPEN+写 STIME record 999),
C                             READ_BACK (读回 STIME + EIG_SID 校验)
C
C 纯 Fortran 运行: 两次写入都正常 → READ_BACK 读到 999,111 → PASS
C 混合运行:        第二次 C++ 写入丢失 → READ_BACK 读 record2 EOF
C                   (IOSTAT=-1) → FAIL 输出 → DIFF
      PROGRAM DRV
      CALL WRITE_L1M
      CALL WRITE_L1M
      CALL READ_BACK
      END
