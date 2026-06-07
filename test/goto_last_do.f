      program prog
      assign 10 to i
      goto i (10, 20)
      goto i, (10, 20)
      goto (10, 20) i
      goto (10, 20), i
10    write(6, '(a)') 'label 10'
      goto 30
20    write(6, '(a)') 'label 20'
30    continue
      end
