        program equivalence_demo
            implicit none
            ! 声明变量
            INTEGER ISYS, OUT, NLPP, ISPBAP, SWITCH
            ! 定义公共块，包含一个大数组
            COMMON /SYSTEM/ ISYS(999)
            ! 变量与数组元素的内存关联
            equivalence (ISYS(1), OUT)
            equivalence (ISYS(2), NLPP)
            equivalence (ISYS(9), ISPBAP)
            equivalence (ISYS(55), SWITCH)
            
            ! 初始化公共块数组（模拟系统配置数据）
            ISYS = 0  ! 所有元素初始化为0
            ISYS(1) = 6  ! 输出设备号（与OUT关联）
            ISYS(2) = 24  ! 每页行数（与NLPP关联）
            ISYS(9) = 1  ! 某种系统标志（与ISPBAP关联）
            ISYS(55) = 0  ! 开关状态（与SWITCH关联）
            
            ! 通过关联变量访问公共块数据
            print *, "通过关联变量访问公共块数据："
            print *, "输出设备号(OUT) = ", OUT          ! 对应ISYS(1)
            print *, "每页行数(NLPP) = ", NLPP        ! 对应ISYS(2)
            print *, "系统标志(ISPBAP) = ", ISPBAP    ! 对应ISYS(9)
            print *, "开关状态(SWITCH) = ", SWITCH    ! 对应ISYS(55)
            print *
            
            ! 修改关联变量，观察公共块数组的变化
            SWITCH = 1  ! 修改开关状态
            ISPBAP = 0  ! 修改系统标志
            print *, "修改关联变量后："
            print *, "ISYS(9) = ", ISYS(9)    ! 应与ISPBAP同步变化
            print *, "ISYS(55) = ", ISYS(55)  ! 应与SWITCH同步变化
            print *
            
            ! 通过数组修改值，观察关联变量的变化
            ISYS(1) = 7  ! 更改输出设备号
            ISYS(2) = 30 ! 更改每页行数
            print *, "修改数组后，关联变量的值："
            print *, "OUT = ", OUT      ! 应与ISYS(1)同步变化
            print *, "NLPP = ", NLPP    ! 应与ISYS(2)同步变化

        end program equivalence_demo