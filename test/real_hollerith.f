      program main
        real ra 
        data ra /4Habcd/

        ra = "4H1234"

        if (ra == "4H1234") then
            print *,"YES"
        endif
      end