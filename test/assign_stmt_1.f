      program prog
      assign 15 to i
      goto i
10    continue
      write(*,*) 'jumped into label 10.'
15    continue
      write(*,*) 'jumped into label 15.'
20    continue
      write(*,*) 'jumped into label 20.'
      assign 40 to i
25    continue
      write(*,*) 'jumped into label 25.'
30    continue
      write(*,*) 'jumped into label 30.'
      goto i
35    continue
      write(*,*) 'jumped into label 35.'
40    continue
      end
