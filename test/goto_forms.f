      program prog
      assign 15 to i
      i = 20
      assign 10 to i
      write(*,*) 'the value of i is', i
      goto i (10, 15, 20)
      goto i, (10, 15, 20)
      goto 20
      j = 1
      goto (10, 20) j
      goto (10, 20), j
      goto i
10    continue
      write(*,*) 'jumped into label 10.'
15    continue
      write(*,*) 'jumped into label 15.'
20    continue
      write(*,*) 'jumped into label 20.'
      end
