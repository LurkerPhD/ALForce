      subroutine sub
        INTEGER setref(2)
        LOGICAL modflg
        INTEGER ISYS
        
        setref(1)=4HGVRF
        modflg=3
        if ( setref(1)==4HGVRF .and. modflg ) !if与换行符号&连用转出的4HGVRF字符串会出bug，文件例子acptvc.f 202行
     &  write(*,*) "abd"
      end
      
      
      program main
      call sub
      end 