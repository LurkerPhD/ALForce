      program main
        character*4 a, b(2)
        data a  /4HABCD/, b/4H1235, 4habcd/
        if(a.eq.4HABCD)then
            print*,"correct"
        else
            print*,"wrong"
        endif

        if (b(1)=="1235")then 
            print*,"correct"
        else
            print*,"wrong"
        endif

        end

