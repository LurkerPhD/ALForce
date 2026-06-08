        PROGRAM ibset_example
            IMPLICIT NONE
            INTEGER :: x, pos, result
            
            ! 设置初始值和位位置
            x = 5       ! 二进制表示: 0101
            pos = 1     ! 从0开始的位位置（最低位为0）
            
            ! 使用 IBSET 将 x 的第 pos 位设置为 1
            result = IBSET(x, pos)
            
            ! 输出结果
            WRITE(*,*) '原始值 x =', x
            WRITE(*,*) '位位置 pos =', pos
            WRITE(*,*) '使用 IBSET 后的结果 =', result
        END PROGRAM