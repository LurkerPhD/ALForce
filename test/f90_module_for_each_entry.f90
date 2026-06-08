      module my_module
        ! Character,save:: BULKNB_card(400)*1, BULKNB_cards*400
        ! Common /BULKCB/ BULKNB_cards
        ! Equivalence (BULKNB_cards,BULKNB_card(1))
          Character,save:: BULKNB_cards*19
          data BULKNB_cards /'1,2,3,4,5,6,7,8,9,0'/
        end
          subroutine foo1
        use my_module
        implicit none
        integer local
        entry foo2
        local = 5
        Call MSCCQI5 (BULKNB_cards(3:10),2,local)
      end 
      subroutine MSCCQI5(str,start,end)
        character*8 str
        integer start, end
        print*,str(start:end)
        end
        program main
          implicit none
          call foo1
          ! call foo2
        end program main