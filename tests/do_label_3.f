      program prog
      do 10 i=1,10
        do 20 j=1,2
          if (i .eq. 5) goto 10
          print*, i, j
   20   continue
   10 continue
      end
