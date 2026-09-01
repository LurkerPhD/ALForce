! gap_module_char_array_scalar_init — 来源: benchmarks/MYSTRAN/Source/Modules/MODEL_STUF.f03
! 生产周期: Modules/MODEL_STUF  失败: BUILD_FAIL
!
! 根因: 模块级 explicit-shape 数组带"声明时标量初始化"
!       (CHARACTER(LEN(BLNK_SUB_NAM)) :: ERR_SUB_NAM(MEFE) = ' ')
!       时, emitter 的 module explicit-shape array 分支
!       (src/cpp_ir/emitter.py _emit_global_var) 把标量 init 直接裸拼,
!       不加花括号:
!           f2c::fstring<31> F2C_ABI_MODULE(model_stuf, err_sub_nam)[1000] = " ";
!       C++ 数组初始化必须用花括号 { ... } 包裹, g++ 报:
!           error: array must be initialized with a brace-enclosed initializer
!       Fortran 语义: 标量 ' ' 应用到全部 1000 个元素。
!       对照: 数组构造器 (/.../) 与 DATA 语句路径生成 { ... } 花括号初始化
!       (gap_char_array_init_single_quotes, gap_data_char_array_no_braces),
!       唯"声明时标量初始化"路径触发本缺陷。
!       探针: INTEGER :: IVALS(10) = 5 同样生成 f2c_integer ...[10] = 5;
!       (无花括号, 同一编译错误) —— 泛化修复面, 但生产无该类型实例。
!
! Fortran:   通过 (gfortran 编译并运行, exit 0, 输出 PASS)
! deepf2c:   失败 (生成的 C++ 编译错误: array must be initialized with a
!            brace-enclosed initializer)
      MODULE GAP_MODULE_CHAR_ARR_SCALAR_INIT
      IMPLICIT NONE
      CHARACTER(LEN=31) :: ERR_SUB_NAM(1000) = ' '
      END MODULE GAP_MODULE_CHAR_ARR_SCALAR_INIT

      PROGRAM GAP_CHAR_ARR_SCALAR_INIT_MAIN
      USE GAP_MODULE_CHAR_ARR_SCALAR_INIT, ONLY : ERR_SUB_NAM
      IMPLICIT NONE
      IF (ERR_SUB_NAM(1) == ' ' .AND. ERR_SUB_NAM(1000) == ' ') THEN
         PRINT *, 'PASS: all elements blank-initialized'
      ELSE
         PRINT *, 'FAIL: ERR_SUB_NAM(1)=[', ERR_SUB_NAM(1), ']'
      ENDIF
      END PROGRAM GAP_CHAR_ARR_SCALAR_INIT_MAIN
