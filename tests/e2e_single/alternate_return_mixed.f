c     Alternative return mixed with normal arguments (F77 pattern)
      subroutine sub_mix(a, *, b, *)
      real a, b
      if (a .lt. 0) return 1
      if (b .lt. 0) return 2
      write(6, '(2f6.1)') a, b
      return
      end

      program prog
      write(6, '(a)') 'Test 1: both positive'
      call sub_mix(1.0, *10, 2.0, *20)
      goto 99
10    write(6, '(a)') 'alt1 triggered'
      goto 99
20    write(6, '(a)') 'alt2 triggered'
99    continue

      write(6, '(a)') 'Test 2: a negative'
      call sub_mix(-1.0, *30, 2.0, *40)
      goto 98
30    write(6, '(a)') 'alt1 triggered'
      goto 98
40    write(6, '(a)') 'alt2 triggered'
98    continue

      write(6, '(a)') 'Test 3: b negative'
      call sub_mix(1.0, *50, -2.0, *60)
      goto 97
50    write(6, '(a)') 'alt1 triggered'
      goto 97
60    write(6, '(a)') 'alt2 triggered'
97    continue
      end
