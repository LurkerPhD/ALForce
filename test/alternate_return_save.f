c     Alternative return with SAVE state tracking calls
      subroutine sub_state(n, *)
      integer call_count
      save call_count
      data call_count /0/
      call_count = call_count + 1
      if (call_count .ge. n) return 1
      write(6, '(a,i2)') 'call #', call_count
      return
      end

      program prog
c     First series: trigger alt return after 2 calls
      do i=1,3
        call sub_state(2, *10)
        goto 99
10      write(6, '(a)') '-- alt return triggered --'
99      continue
      enddo
      end
