      PROGRAM EXAMPLE
         INTEGER*4 CFVAREA(20)    ! 定义一个长度为20的整型数组
         INTEGER I1              ! 定义整型变量I1
         CHARACTER*9 CHRINTS(1)  ! 定义一个长度为1的字符数组，每个元素长度为9
         
         ! 初始化数组元素
         DO I1 = 1, 20
            CFVAREA(I1) = I1 * 10  ! 简单赋值，实际应用中可能来自其他计算或输入
         END DO
         
         ! 设置I1的值，确保I1+15不超过数组边界
         I1 = 5
         
         PRINT *, 'CHRINTS = "', CHRINTS, '"'
         
         ! 将CFVAREA(I1+15)的值格式化为带1个空格前缀和8位整数的字符串
         WRITE(CHRINTS,'(1x,i8)') CFVAREA(I1+15)
         
         ! 输出结果
         PRINT *, 'CFVAREA(I1+15) =', CFVAREA(I1+15)
         PRINT *, 'CHRINTS = "', CHRINTS, '"'
      END PROGRAM EXAMPLE