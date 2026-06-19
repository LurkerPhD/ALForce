      PROGRAM TEST_IBCLR
      IMPLICIT INTEGER (A-Z)
      
C     1. 基础用法
      WRITE(*, '(A)') '=== 1. 基础用法 ==='
      WRITE(*, '(A, I2)') 'IBCLR(7, 0) = ', IBCLR(7, 0)
      WRITE(*, '(A, I2)') 'IBCLR(7, 1) = ', IBCLR(7, 1)
      WRITE(*, '(A, I2)') 'IBCLR(7, 2) = ', IBCLR(7, 2)
      WRITE(*, *)
      
C     2. 边界情况（已经是 0 的位不会变化）
      WRITE(*, '(A)') '=== 2. 边界情况 ==='
      WRITE(*, '(A, I2)') 'IBCLR(5, 0) = ', IBCLR(5, 0)
      WRITE(*, '(A, I2)') 'IBCLR(5, 1) = ', IBCLR(5, 1)
      WRITE(*, *)
      
C     3. 大数字示例（16 位全1清零最高位）
      WRITE(*, '(A)') '=== 3. 大数字示例 ==='
      WRITE(*, '(A, I6)') 'IBCLR(65535, 15) = ', IBCLR(65535, 15)
      WRITE(*, *)
      
C     4. 实用示例：位标志操作
      WRITE(*, '(A)') '=== 4. 实用示例：清除标志位 ==='
      STATUS = 0
      FLAG_ERR = 1
      FLAG_WARN = 2
      FLAG_INFO = 4
      
C     设置所有标志（模拟）
      STATUS = STATUS + FLAG_ERR
      STATUS = STATUS + FLAG_WARN
      STATUS = STATUS + FLAG_INFO
      WRITE(*,'(A, I4, A)')'STATUS=',STATUS,'(111)'
      
C     清除警告标志（bit 1）
      STATUS = IBCLR(STATUS, 1)
      WRITE(*,'(A, I4, A)')'STATUS=',STATUS,'(101)'
      
      STOP
      END