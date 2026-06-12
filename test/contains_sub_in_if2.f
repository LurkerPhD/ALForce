      
  
      
      program contains_sub_in_if
        integer i,a,b,n1,n2,m1
        parameter(i=1)
     
        if (is_a_hard_edge(1,2,2)) then
          print*, "ok"
        else
          print*, "fail"
        endif
        if (is_a_hard_edge(1,1,2)) then
          print*, "fail"
        else
          print*, "ok"
        endif
        if (is_a_hard_edge(15,9,200)) then
          print*, "fail"
        else
          print*, "ok"
        endif

      contains
     

       logical function is_a_hard_edge(n1,n2,n3)!contains函数用作条件语句转不出来lamdba表达式
       integer n1,n2,n3
  
       is_a_hard_edge=(n1+n2>n3)
  
       
       end function is_a_hard_edge


      end