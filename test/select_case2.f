        program example
        
        INTEGER locatecode(3),nSides

        nSides = 1

        locatecode(1) = 4801

        select case (locatecode(1))
C         CQUAD4,CQUADR
          case (2958,8009)
            nSides = 0
C         CQUAD8
          case (4701)
            nSides = 1
C         CTRIA3,CTRIAR
          case (5959,9200)
            nSides = 2
C         CTRIA6
          case (4801)
            nSides = 3
C         CPENTA
          case (4108)
            nSides = 4
C         CTETRA
          case (5508)
            nSides = 5
C         CHEXA
          case (7308)
            nSides = 6
C         Non of above
          case default
            continue
        end select

        print *, "nSides : ", nSides

        end