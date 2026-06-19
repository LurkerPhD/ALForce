      subroutine foo
        implicit none
        integer, allocatable :: jtab(:,:,:)
        allocate(jtab(2,3,4))
        jtab(1,1,1) = 111
        jtab(1,2,1) = 121
        jtab(1,3,1) = 131
        jtab(2,1,1) = 211
        jtab(2,2,1) = 221
        jtab(2,3,1) = 231
        jtab(1,1,2) = 112
        jtab(1,2,2) = 122
        jtab(1,3,2) = 132
        jtab(2,1,2) = 212
        jtab(2,2,2) = 222
        jtab(2,3,2) = 232
        jtab(1,1,3) = 113
        jtab(1,2,3) = 123
        jtab(1,3,3) = 133
        jtab(2,1,3) = 213
        jtab(2,2,3) = 223
        jtab(2,3,3) = 233
        jtab(1,1,4) = 114
        jtab(1,2,4) = 124
        jtab(1,3,4) = 134
        jtab(2,1,4) = 214
        jtab(2,2,4) = 224
        jtab(2,3,4) = 234
        print*, jtab
        end subroutine
  
      program main
        call foo
      end program
