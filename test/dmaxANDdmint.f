C     Fortran77 修复示例：双精度数组/标量的最小值计算
C     行结构：第1列C为注释，第7-72列写代码（兼容Fortran77标准）
      PROGRAM MIN_CALC
C     1. 类型声明：REAL*8表示双精度实数（Fortran77常用扩展）
      REAL*8 CUT,X1,X2,XMINT
C     2. 维度声明：需在类型声明后、参数/数据初始化前
      DIMENSION XMINT(3), CUT(12)
C     3. 参数声明：标量X1/X2为常量（双精度2.0D0）
      PARAMETER (X1=2.0D0, X2=2.0D0)
C     4. 数据初始化：给数组CUT的12个元素赋双精度2.0D0（Fortran77兼容写法）
      DATA CUT/12*2.0D0/

C     核心计算：取CUT(1)、X1、X2的双精度最小值，赋值给XMINT(1)
      XMINT(1) = DMIN1(CUT(1), X1, X2)

C     打印结果：验证计算是否正确（Fortran77的WRITE语句格式）
      WRITE(*,100) 'CUT(1) = ', CUT(1)
      WRITE(*,100) 'X1 = ', X1
      WRITE(*,100) 'X2 = ', X2
      WRITE(*,200) 'XMINT(1) = ', XMINT(1)

C     格式声明：F15.6表示浮点数占15列，保留6位小数（双精度兼容）
100   FORMAT(A, F15.6)
200   FORMAT(A, F15.6, /, '计算完成！')

      STOP  ! Fortran77程序结束标志
      END