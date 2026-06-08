      PROGRAM cray_pointer_example
      implicit none
      INTEGER VALUE
      INTEGER IPTR

      POINTER (PTR, IPTR)  ! PTR 是指针，IPTR 是指针指向的对象
      
      VALUE = 42
      
      PTR = LOC(VALUE)     ! 将 PTR 指向 VALUE 的地址
      PRINT *, 'Original 值: ', IPTR
      
      IPTR = 100           ! 通过指针修改 VALUE 的值
      PRINT *, 'VALUE 值: ', VALUE
      PRINT *, 'IPTR 值: ', IPTR
      
      ! PRINT *, 'PTR 值: ', PTR
      PTR = 200            ! IPTR 和 VALUE 链接成功后就没有PTR什么事了，随便改
      PRINT *, 'PTR 值: ', PTR

      PRINT *, 'VALUE 值: ', VALUE
      ! PRINT *, 'IPTR 值: ', IPTR ! 此时IPTR指向内存200的位置，再访问就会报错
      
      END
