        program test_dmax1
        implicit none
        double precision a, b, c, max_val
        
        a = 3.14d0
        b = 2.718d0
        c = 1.618d0
        
        ! 计算3个双精度数的最大值
        max_val = DMAX1(a, b, c)
        ! print *, "最大值：", max_val  ! 输出：3.1400000000000001
        ! 不同格式输出（重点）
        ! print *, "默认格式：", max_val  ! 默认输出（可能带很多小数位）
        print '(A, F10.4)', "保留4位小数：", max_val  ! 总宽度10，保留4位小数
        print '(A, F8.2)',  "保留2位小数：", max_val  ! 总宽度8，保留2位小数
        ! print '(A, ES12.3)',"科学计数法（3位小数）：", max_val  ! 科学计数法，3位小数
        
        ! 也支持更多参数
        print *, "DMAX1(5.0d0, 3.0d0, 9.0d0, 7.0d0) = ", 
     &         DMAX1(5.0d0, 3.0d0, 9.0d0, 7.0d0)  ! 输出：9.0
        
        stop
        end