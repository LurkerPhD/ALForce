! 与调用方 EXTERNAL 声明的名字**同名**的模块过程 —— 它不得被够到。
! 返回 .TRUE.(顶层那个返回 .FALSE.), 使绑定错误在做与 gfortran 的逐字对拍时
! 表现为一枚翻转的 T/F, 而不是隐形的(两个实现同值时运行结果相同)。
      MODULE LA_XISNANY
      INTERFACE LA_ISNANY
         MODULE PROCEDURE SISNANY
      END INTERFACE
      CONTAINS
      LOGICAL FUNCTION SISNANY( X )
      REAL X
      SISNANY = .TRUE.
      END FUNCTION SISNANY
      END MODULE LA_XISNANY
