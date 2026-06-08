      program prog
      integer value
    !   print *, '请输入一个1~3之间的任意一个整数：'
    !   read(*,*) value
      value = 1
      if (1 .eq. value) then
          assign 10 to i
      else if (2 .eq. value) then
          assign 15 to i
      else if (3 .eq. value) then
          assign 20 to i
      else
          print *, '输入有误！'
          stop
5     end if
      goto i
10    continue
      write(*,*) 'jumped into label 10.'
      assign 25 to i
      goto 5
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
