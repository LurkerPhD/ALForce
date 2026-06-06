      subroutine sub3(num, *, *, *)
      if (num .eq. 1) return 1
      if (num .eq. 2) return 2
      if (num .eq. 3) return 3
      return
      end

      program prog
c     Three-label alternative return
      do num=1, 4
        call sub3(num, *11, *22, *33)
        write(6, *) 'normal return'
        goto 99
11      write(6, *) 'alt return 1'
        goto 99
22      write(6, *) 'alt return 2'
        goto 99
33      write(6, *) 'alt return 3'
99      continue
      enddo
      end
