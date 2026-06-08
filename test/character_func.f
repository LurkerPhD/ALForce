      program main 
      integer chrxi
      CHARACTER *4   CHRX

      print*, chrxi(), chrx()

      end

      CHARACTER *4 function chrx
      chrx = "ABCD" 
      end

      integer function chrxi
      chrxi = 3
      end