      PROGRAM IORExample
          INTEGER :: A, B, Result
  
          A = 12   ! 二进制表示为 00001100
          B = 5    ! 二进制表示为 00000101
  
          Result = IOR(A, B)  ! 按位“或”操作，结果为 00001101，即十进制的 13
  
          PRINT *, 'The result of IOR(A, B) is:', Result
      END PROGRAM IORExample
