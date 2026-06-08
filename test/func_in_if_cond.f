        subroutine chkpst()
        implicit none
        character*20 nosupport
        nosupport = 'Piezo-electric'
        if (trim(nosupport).ne.' ') then
            print*, nosupport
        endif
        end

        program main
            call chkpst
        end