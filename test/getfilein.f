      subroutine trinquire()
     
      logical lexist,lopen
      integer numout,lrec
      character*580 cname
      character*480 cform,caccess,cdirect
      
      cname="dsad"
      cform="dsad"
    
      cdirect="dsad"
      numout=1
      lrec=1
      inquire(file=cname,form=cform,access=caccess,direct=cdirect
     + ,exist=lexist,opened=lopen,number=numout,recl=lrec)
      write(*,*)caccess

      return
      end
      program main
 
            call trinquire
            end