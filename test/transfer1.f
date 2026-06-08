      PROGRAM PrintBinaryRepresentation

        INTEGER :: int_var
        DOUBLE precision :: real_var_8
        REAL :: real_var_4
        CHARACTER*128 binary_str

        int_var = 123

        print *, 'int_var = ', int_var

        ! 8字节的INTEGER往8字节的REAL里拷贝二进制
        real_var_4 = TRANSFER(int_var, real_var_4)
        print *, 'real_var_4 = ', real_var_4
    
        ! 8字节数据往16字节里拷贝，不确定是不是fortran的未定义行为
        real_var_8 = TRANSFER(int_var, real_var_8)
        real_var_4 = real_var_8
        print *, 'real_var_8 = ', real_var_4

      END PROGRAM PrintBinaryRepresentation
