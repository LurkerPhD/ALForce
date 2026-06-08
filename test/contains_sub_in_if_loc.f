      program contains_sub_in_if
        integer n1,n2,m1

        if (.not.is_a_hard_edge(n1,n2,m1)) then!contains函数用作里，条件语句中带有逻辑判断仍然转不出lamdba表达式
          write(*,*)"is_a_hard_edge lost define"
        endif
    
        do i=1,10,1
        if (.not.is_a_hard_edge(n1,n2,m1)) cycle!contains函数用作在循环里，条件语句中带有逻辑判断仍然转不出lamdba表达式 
        write(*,*)"cycle" ! 不会输出
        enddo

      contains
       logical function is_a_hard_edge(n1,n2,m1)
       integer n1,n2,m1
       is_a_hard_edge=.false.
       end function is_a_hard_edge
      end