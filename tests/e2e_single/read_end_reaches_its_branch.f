! `READ(...,END=n)` 撞 EOF 必须走 END 分支, 而不是终止进程。
! 回归现场: emitter 不发 `.end(N)`, 运行期当成无 handler -> exit(2)。
      program prog
      integer n
      n = -1
      open(10, file='t_eof_tmp', status='unknown')
      close(10)
      open(10, file='t_eof_tmp')
      read(10, *, end=10) n
      write(6, '(a)') 'NO_BRANCH'
      goto 20
   10 write(6, '(a)') 'END_BRANCH'
   20 continue
      end
