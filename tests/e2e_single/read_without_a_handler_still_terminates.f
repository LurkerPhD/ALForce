! 反向红线: **没有** handler 时撞 EOF 仍必须终止(否则 CGET36 那类循环会复活)。
! 非零退出是**期望**, 用 F2C_EXPECT_EXIT 标记声明。
C F2C_EXPECT_EXIT 2
      program prog
      integer n
      n = -1
      open(10, file='t_eof_tmp', status='unknown')
      close(10)
      open(10, file='t_eof_tmp')
      read(10, *) n
      write(6, '(a)') 'AFTER_READ'
      end
