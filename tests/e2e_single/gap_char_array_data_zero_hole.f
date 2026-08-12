C gap_char_array_data_zero_hole.f — 来源: benchmarks/NASTRAN-95/source/mds/rfopen.f
C NEEDS_FNO_AUTOMATIC
C 生产周期: mds/rfopen  失败: BUILD_FAIL
C
C 根因: CHARACTER*8 数组 ADD(3) 的 DATA 语句只覆盖 ADD(1) 与 ADD(3)，
C       ADD(2) 未初始化（DATA 空洞）。-fno-automatic 下 SUBROUTINE/FUNCTION
C       的局部变量隐式 SAVE（save_param_pass._mark_fno_automatic_save 只处理
C       这两种单元，PROGRAM 不处理），deepf2c 将 DATA 数组提升为 file-scope
C       static 并用 _build_array_static_init 生成 initializer list，对未覆盖
C       位置用整数字面量 "0" 占位：
C           static f2c::arr<f2c::fstring<8>> add = {"@ADD,E ", 0, " .  "};
C       int 0 同时可转为 f2c::fstring<8> 的 fstring(char) 与
C       fstring(const char*)（空指针常量）两个构造函数 → 重载决议歧义，
C       g++ 编译失败。数值数组的 0 占位合法，字符数组（fstring<N>）非法。
C
C Fortran:   通过 (gfortran 编译并运行, exit 0, 有自检输出)
C deepf2c:   失败 (生成的 C++ 编译错误: conversion from 'int' to
C            'f2c::fstring<8>' is ambiguous)
      SUBROUTINE GAP_CHAR_ARRAY_DATA_ZERO_HOLE_SUB
      CHARACTER*8 ADD(3)
      DATA ADD(1), ADD(3) / '@ADD,E ', ' .  ' /
      PRINT *, 'ADD(1)=', ADD(1)
      PRINT *, 'ADD(2)=', ADD(2)
      PRINT *, 'ADD(3)=', ADD(3)
      END
      PROGRAM GAP_CHAR_ARRAY_DATA_ZERO_HOLE
      CALL GAP_CHAR_ARRAY_DATA_ZERO_HOLE_SUB
      END
