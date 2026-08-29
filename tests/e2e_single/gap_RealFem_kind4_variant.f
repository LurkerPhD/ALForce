      program main
      integer lbmsct
      lbmsct=1
      write(*,*) kind(real(lbmsct,4))
      write(*,*) kind(real(lbmsct,8))
      write(*,*) kind(real(lbmsct,kind=4))
      write(*,*) real(lbmsct,4)
      write(*,*) real(lbmsct,8)
      end
