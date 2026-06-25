      program prog
      do 10 i=1,10
        if (i .eq. 5) goto 10
        print*, i
   10 continue
      end
