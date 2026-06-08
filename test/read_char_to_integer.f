      program main
        integer a(3)
        character*10 c, b
        c='helloworld'
        b='1234'

        ! 如果将一个数字字符串写入a，会将ascii码转成十进制数字再写入a
        read(b,'(i3,i1)') a(1), a(2)
        print*, a(1),a(2)

        ! 如果将一个非数字字符串写入a，会将二进制ascii码直接写入a，不够长的补空格
        read(c,'(2a4,a2)') a(1), a(2),a(3)
        print*, a(1),'|',a(2),'|',a(3)
        read(c(1:8),'(2a4)') a(1), a(2)
        print*, a(1),a(2)

        ! 不格式化的char不能传递给 INTEGER 变量
        ! read(c,*) a(1), a(2)
        ! print*, a(1),a(2)
        
        end