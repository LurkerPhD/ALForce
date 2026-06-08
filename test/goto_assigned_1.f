      program prog
      assign 15 to label1
      goto label1(10, 15, 20)
      goto label1, (10, 15, 25)

10    continue
      write(*,*) 'jumped into label 10.'
      stop
15    continue
      write(*,*) 'jumped into label 15.'
      stop
20    continue
      write(*,*) 'jumped into label 20.'
      stop
25    continue
      write(*,*) 'jumped into label 25.'
      stop
      end
