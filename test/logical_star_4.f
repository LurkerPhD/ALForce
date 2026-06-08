
      program tmp
        logical(kind=4):: useNCSsol
        useNCSsol = 4 .eq. 1
        if(useNCSsol)then
          print *, "ture"
        else
          print *, "false"
        endif
      end program tmp