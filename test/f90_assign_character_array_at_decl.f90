      program main
        Integer, Parameter:: BULKRC_rchara=10   ! Rep Bank Area
        dimension BULKRC_rcard(BULKRC_rchara)
        Character, save:: BULKRC_rcard*2='1'

        print*,BULKRC_rcard

      end