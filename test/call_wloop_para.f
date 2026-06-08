      PROGRAM main
        integer nddl(1)
        nddl=123456
        assign 947 to IFMT
 947    format( 13x, 3( 2x,i9, 2(3x,a4,4x) ), 2x,i9 )
        write(*,IFMT) (nddl(ix),ix=1,1)
      END

      ! assign 947 to IFMT 转换成了 ifmt_stmt_label = 947;
