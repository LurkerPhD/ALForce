        program example
        
        INTEGER locatecode(3),nSides
        
        ! do i = 1, 3
        !     locatecode(i) = i * 2  
        ! end do

        locatecode(1) = 4701

        nSides = 1

        select case (locatecode(1))
C         2D: CQUAD4,CQUADR,CQUAD8,CTRIA3,CTRIAR,CTRIA6 -> 2 sides
          case (2958,8009,4701,5959,9200,4801)
             nSides = 2
C         3D: CTETRA -> 4 sides
          case (5508)
             nSides = 4
C         3D: CPENTA -> 5 sides
          case (4108)
             nSides = 5
C         3D: CHEXA -> 6 sides
          case (7308)
             nSides = 6
C         Non of above -> 0 sides to check -> 0 elements to check
          case default
             nSides = 0
        end select

        print *, "nSides : ", nSides
        end