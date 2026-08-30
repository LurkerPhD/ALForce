! gap_data_char_array_no_braces — 来源: benchmarks/MYSTRAN/Source/Modules/DOF_TABLES.f90
! 生产周期: find_bad_apples batch 024 (Modules/DOF_TABLES)  失败: BUILD_FAIL
!
! 根因: CHARACTER 数组 + DATA 语句初始化时, deepf2c 把 DATA 的第一个
!       元素生成为无花括号的字符串字面量初始化, 且其余 DATA 值全部丢失:
!           f2c::fstring<2> F2C_ABI_MODULE(gap_dof_table, usetstr_table)[16 * 2] = "G ";
!       C++ 数组初始化必须用花括号 { ... } 包住每个元素, g++ 报:
!           error: array must be initialized with a brace-enclosed initializer
!       对照: 同项目其它文件 (如 UTIL/GET_OU4_MAT_STATS.cpp) 相同模式生成
!       的是正确的 {"...", "...", ...} 花括号初始化, 说明缺陷只在特定
!       DATA 数组初始化路径触发。
!
! Fortran:   通过 (gfortran 编译并运行, exit 0, 输出 DATA1=G  DATA32=0)
! deepf2c:   失败 (生成的 C++ 编译错误: array must be initialized with a
!            brace-enclosed initializer)
      MODULE GAP_DOF_TABLE
      IMPLICIT NONE
      CHARACTER(2) :: USETSTR_TABLE(16,2)
      DATA USETSTR_TABLE/'G ','M ','N ','SA','SB','SG','SZ','SE','S ','F ','O ','A ','R ','L ','U1','U2', &
                         '0 ','0 ','0 ','0 ','0 ','0 ','0 ','0 ','0 ','0 ','0 ','0 ','0 ','0 ','0 ','0 '/
      END MODULE
      PROGRAM GAP_DATA_CHAR_ARRAY_NO_BRACES
      USE GAP_DOF_TABLE
      IMPLICIT NONE
      WRITE(*,*) 'DATA1=', USETSTR_TABLE(1,1), ' DATA32=', USETSTR_TABLE(16,2)
      END
