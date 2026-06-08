      subroutine sub
        character name*16
        integer nu2
        nu2=129
        name = " "
        if(len_trim(name).eq.NONE)then
          write(*,*)file,"文件操作文件名不能为空"
        endif
     
        open(unit=nu2,file=name//'.dat',status='old')!文件操作文件名不能为空
        
      end
      program main
      call sub
      end