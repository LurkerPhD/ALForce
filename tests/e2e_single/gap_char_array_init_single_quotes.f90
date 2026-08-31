! gap_char_array_init_single_quotes — 来源: benchmarks/MYSTRAN/Source/Modules/ALLOCATED_ARRAY_DATA.f90
! 生产周期: Modules/ALLOCATED_ARRAY_DATA  失败: DIFF
!
! 根因: 模块级 CHARACTER 数组带数组构造器初始化 ((/ 'ABAND...', 'AGRID...' /))
!       时, deepf2c 的 _module_global_init_str (lower_to_cppir.py) 中
!       HirArrayConstructor 分支对每个元素用 str(elem.value) 直接渲染,
!       保留了 Fortran 单引号拼写, 外层 _fortran_to_cpp_string 只处理以
!       ' 开头的整体字符串, 对 { ... } 列表无效:
!           f2c::fstring<31> ...[588] = {'ABAND ...', 'AGRID ...', ...};
!       这是 C++ multi-char 字符字面量 (类型 int), 不是字符串。
!       fstring<N>::fstring(char) 构造函数只保存截断后的末字符, 每个
!       条目变成全空格 -> ALLOCATED_MEMORY 按名匹配 INDEX 失败 (INDEX=0),
!       ALLOCATED_ARRAY_MEM 永不更新, DEALLOCATE 全部报告
!       "DEALLOCATED 0.00E+00 MB" (golden: 2.95E+00 MB) -> SB-HEXA08-... DIFF。
!       对照: 同文件 PARAMETER 常量数组走 const 路径生成正确双引号;
!       普通模块变量 (本例) 走静态初始化路径触发缺陷。
!
! Fortran:   通过 (gfortran 编译并运行, exit 0, 输出 STFKEY found at index 3)
! deepf2c:   失败 (生成的 C++ 运行输出 STFKEY not found, FOUND = 0)
      MODULE GAP_CHAR_ARR_NAMES
      IMPLICIT NONE
      CHARACTER(31) :: NAMES(4) = (/ 'ALPHA                         ', &
                                     'BETA                          ', &
                                     'STFKEY                        ', &
                                     'STF3                          ' /)
      END MODULE GAP_CHAR_ARR_NAMES

      PROGRAM GAP_CHAR_ARRAY_INIT_SINGLE_QUOTES
      USE GAP_CHAR_ARR_NAMES, ONLY : NAMES
      IMPLICIT NONE
      INTEGER :: I
      INTEGER :: FOUND
      FOUND = 0
      DO I = 1, 4
         IF (NAMES(I)(1:6) == 'STFKEY') THEN
            FOUND = I
         ENDIF
      ENDDO
      IF (FOUND == 3) THEN
         PRINT *, 'PASS: STFKEY found at index 3'
      ELSE
         PRINT *, 'FAIL: STFKEY not found, FOUND =', FOUND
      ENDIF
      END PROGRAM GAP_CHAR_ARRAY_INIT_SINGLE_QUOTES
