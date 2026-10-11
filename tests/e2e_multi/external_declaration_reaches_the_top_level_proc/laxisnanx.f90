! 与调用方 EXTERNAL 声明的名字**同名**的模块过程 —— 它不得被够到。
! 返回 .TRUE. (顶层那个返回 .FALSE.), 使绑定错误在做与 gfortran 的逐字对拍时
! 表现为一枚翻转的 T/F, 而不是隐形的(两个实现同值时运行结果相同)。
!
! 迁移自 tests/unit/test_external_beats_module_proc.py (2026-10-11); 文本判据
! 在 tests/codegen_check_multi/external_declaration_beats_a_module_procedure。
      MODULE LA_XISNANX
      INTERFACE LA_ISNAN
         MODULE PROCEDURE SISNANX
      END INTERFACE
      CONTAINS
      LOGICAL FUNCTION SISNANX( X )
      REAL X
      SISNANX = .TRUE.
      END FUNCTION SISNANX
      END MODULE LA_XISNANX
