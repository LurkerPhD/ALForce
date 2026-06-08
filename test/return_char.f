        CHARACTER*(*) FUNCTION MAKNAM ()
        MAKNAM = "MAKNAM"
        return 
        end function

        program main
            CHARACTER*8 MAKNAM, str
            str = MAKNAM()
            print*, str
        end