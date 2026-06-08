      
  
      
      program contains_sub_in_if
        integer i,a,b,n1,n2,m1
        parameter(i=1)
     
        !call is_a_hard_edge(n1,n2,m1)  
        if (is_a_hard_edge(n1,n2,m1)) then
            nhard=nhard+1
       
          endif
          if (is_a_hard_edge(n2,n3,m2)) then
            nhard=nhard+1
      
          endif
          if (is_a_hard_edge(n1,n3,m3)) then
            nhard=nhard+1
  
          endif

      contains
     

       logical function is_a_hard_edge(n1,n2,n3)!contains函数用作条件语句转不出来lamdba表达式
       integer n1,n2,n3
  
       is_a_hard_edge=.false.
  
       
       end function is_a_hard_edge


      end