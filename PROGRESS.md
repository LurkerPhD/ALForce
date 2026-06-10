# DeepF2C 测试驱动开发计划

> **基线**: 所有非黑名单测试。**黑名单**（`gfortran`/`convert`/`build`/`diff`）不纳入开发。
> **验证方式**: `python run.py` 全Phase PASS则勾选。**输出特性优先级最高**（PASS依赖输出对比）。

**状态标记**: ⊘ EXCLUDED（黑名单排除） | ⏳ BLOCKED（gfortran黑名单，待ifort验证） | `[ ]` 未通过 | `[x]` 已PASS

**当前统计**: PASS=167 | DIFF=146 | FAIL=3 | C++ BUILD=316/517 | BUILD FAIL=200 | CONVERT FAIL=45

---

# 最近修复记录（第5轮）
- PARAMETER变量加入`_emitted_vars`防止重复声明
- `_pending_merge_decls`合并声明加入`_emitted_vars`
- 隐式变量声明时检查`_emitted_vars`跳过已发射变量
- 子程序参数名统一小写(避免N/n不匹配)
- 函数体添加隐式变量声明(`_emit_function`)
- 修复: `call_subroutine_stmt_2` redeclaration, `subroutine_3/8` → DIFF

---

# Phase 1: 输出特性（最高优先级）

> 测试通过依赖 Fortran vs C++ stdout 对比，输出特性必须最先确保正确。
### 1.1 PRINT 语句

#### PRINT 基本

- [ ] ❌ BUILD FAIL      `test/print.f`


### 1.2 WRITE 语句

#### WRITE ADVANCE=

- [x] `test/write_advance.f`

#### WRITE ERR=

- [x] `test/write_err.f`

#### WRITE IOSTAT=

- [ ] ⚠ DIFF      `test/write_iostat.f`

#### WRITE 格式化

- [x] `test/write_format_with_colon.f`

#### WRITE 列表定向

- [x]  `test/write_star.f`
- [ ] ⚠ DIFF     `test/write_star_real_star_4.f`
- [ ] ⚠ DIFF      `test/write_star_real_star_8.f`

#### WRITE 基本

- [ ] ❌ BUILD FAIL      `test/write.f`

#### WRITE 格式化

- [ ] `test/write_double.f` (⏳ GFORTRAN)
- [ ] `test/write_fmt_double.f` (⏳ GFORTRAN)

#### WRITE 混合I/O

- [ ] ⚠ DIFF      `test/write_read_unformatted.f`

#### WRITE 边缘场景

- [ ] ⚠ DIFF      `test/write_cref.f`
- [ ] `test/write_extra_parentheses.f` (⏳ GFORTRAN)
- [ ] ⚠ DIFF      `test/write_name.f`
- [x] `test/write_pow.f`
- [ ] `test/write_stmt_1.f` (⏳ GFORTRAN)


### 1.3 WRITE 隐含DO

#### WRITE 隐含DO

- [x] `test/write_implied_do_1.f`
- [x] `test/write_implied_do_2.f`
- [x] `test/write_implied_do_3.f`
- [x] `test/write_implied_do_4.f`
- [x] `test/write_implied_do_5.f`
- [ ] ⚠ DIFF      `test/write_read_end_err_implied_do.f`


### 1.4 内部WRITE

#### 内部WRITE

- [x] `test/write_internal_file.f`
- [ ] ❌ BUILD FAIL      `test/write_internal_file_2.f`
- [x] `test/write_internal_file_3.f`
- [ ] ⚠ DIFF      `test/write_internal_file_4.f`


### 1.5 FORMAT 语句

#### FORMAT P/E缩放

- [ ] ❌ BUILD FAIL      `test/format_escape.f`
- [ ] `test/format_pe.f` (⏳ GFORTRAN)

#### FORMAT 基本

- [ ] ⚠ DIFF      `test/format.f`
- [ ] ⚠ DIFF      `test/formats.f`

#### FORMAT 复用

- [x] `test/format_used_twice.f`

#### FORMAT 字符串空白

- [x] `test/format_str_blank_str.f`

#### FORMAT 嵌套

- [x] `test/format_nested.f`

#### FORMAT 引号

- [x] `test/format_quote_syndrome.f`

#### FORMAT 标签

- [x] `test/label_format.f`

#### FORMAT 语句

- [x] `test/format_stmt_1.f`


---

# Phase 2: 输入特性

### 2.1 READ 语句

#### READ END/ERR/IOSTAT

- [x] `test/read_end.f`
- [ ] ❌ BUILD FAIL      `test/read_end_empty.f`
- [x] `test/read_end_err.f`
- [ ] ❌ BUILD FAIL      `test/read_end_err_star_double.f`
- [ ] ❌ BUILD FAIL      `test/read_err.f`
- [ ] ⚠ DIFF      `test/read_fmt_past_end_of_line.f`
- [ ] ❌ BUILD FAIL      `test/read_iostat_end_err_1.f`
- [ ] ❌ BUILD FAIL      `test/read_iostat_end_err_2.f`
- [ ] ⚠ DIFF      `test/read_iostat_from_file.f`
- [ ] ❌ BUILD FAIL      `test/read_iostat_from_string.f`
- [ ] ⚠ DIFF      `test/read_rec_iostat.f`
- [ ] ❌ BUILD FAIL      `test/read_test_1_iostat.f`

#### READ 列表定向

- [ ] ❌ BUILD FAIL      `test/read_star.f`
- [ ] ❌ BUILD FAIL      `test/read_star_empty.f`
- [ ] ❌ BUILD FAIL   `test/read_star_integer.f` (⊘ DIFF)
- [ ] ❌ BUILD FAIL      `test/read_star_print_star.f`

#### READ 基本

- [ ] `test/read_format.f` (⊘ DIFF)
- [ ] `test/read_i.f` (⏳ GFORTRAN)
- [ ] ❌ BUILD FAIL      `test/read_test_1.f`
- [ ] ❌ BUILD FAIL      `test/read_test_2.f`
- [ ] ❌ BUILD FAIL      `test/read_test_3.f`

#### READ 多行

- [ ] `test/read_lines.f` (⊘ DIFF)

#### READ 字符转换

- [ ] ❌ BUILD FAIL      `test/read_char_to_integer.f`

#### READ 格式化

- [ ] `test/read_fmt_double.f` (⏳ GFORTRAN)
- [ ] `test/read_fmt_real.f` (⊘ DIFF)
- [ ] `test/read_fmt_slash.f` (⊘ DIFF)
- [ ] ❌ BUILD FAIL   `test/read_fmt_string.f` (⊘ DIFF)
- [ ] ❌ BUILD FAIL   `test/read_fmt_x.f` (⊘ DIFF)

#### READ 隐含DO

- [ ] ❌ FAIL (timeout)      `test/read_implied_do_1.f`

#### READ 非格式化

- [ ] `test/read_unformatted_str_arr.f` (⏳ GFORTRAN)


---

# Phase 3: I/O 文件操作

### 3.1 文件操作

#### BACKSPACE

- [x] `test/backspace.f`

#### FLUSH

- [x] `test/flush.f`
- [ ] ⚠ DIFF      `test/flush_external.f`
- [x] `test/flush_intrinsic.f`

#### INQUIRE

- [ ] ❌ BUILD FAIL      `test/inquire.f`
- [ ] ⚠ DIFF      `test/inquire_extended.f`
- [ ] ⚠ DIFF      `test/inquire_opened.f`

#### NAMELIST

- [ ] ❌ BUILD FAIL      `test/namelist.f`
- [ ] ❌ BUILD FAIL      `test/namelist_f90.f90`

#### OPEN ACCESS/RECL

- [ ] `test/open_recl_direct.f` (⏳ GFORTRAN)

#### OPEN ACTION

- [ ] ❌ BUILD FAIL      `test/open_action.f`
- [ ] ⚠ DIFF      `test/open_position_action.f`

#### OPEN BLANK

- [x] `test/open_blank.f`

#### OPEN DELIM

- [ ] ⚠ DIFF      `test/open_delim.f`

#### OPEN PAD

- [ ] `test/open_pad_iostat.f` (⏳ GFORTRAN)

#### OPEN POSITION

- [ ] ⚠ DIFF      `test/open_position.f`

#### OPEN REPLACE

- [ ] ❌ BUILD FAIL      `test/open_replace.f`

#### OPEN STATUS

- [ ] ⚠ DIFF      `test/open_status.f`

#### OPEN 基本

- [ ] ❌ BUILD FAIL      `test/openFile.f`

#### OPEN 读写

- [ ] ❌ BUILD FAIL    `test/open_write_read.f`
- [x] `test/open_write_read_2.f`

#### OPEN 链式

- [ ] ⚠ DIFF      `test/open_chain.f`

#### REWIND

- [x] `test/rewind.f`

#### STREAM I/O

- [ ] ⚠ DIFF      `test/stream_io.f90`

#### 直接访问I/O

- [ ] ❌ BUILD FAIL      `test/direct_io1.f`
- [ ] ❌ BUILD FAIL      `test/direct_io2.f`

#### 非推进I/O

- [x] `test/non_advancing_io.f90`

#### 非格式化I/O

- [ ] ⚠ DIFF      `test/unformatted_experiments.f`


---

# Phase 4: 程序单元

### 4.1 PROGRAM

#### PROGRAM 边缘

- [x] `test/comment_out_of_function.f`

#### 隐含PROGRAM

- [x] `test/implied_program.f`
- [x] `test/implied_trailing_program.f`


### 4.2 SUBROUTINE

#### CALL SUBROUTINE

- [ ] ❌ BUILD FAIL      `test/call_subroutine_stmt_2.f`
- [ ] ❌ BUILD FAIL      `test/call_subroutine_stmt_3.f`
- [ ] ❌ BUILD FAIL      `test/call_subroutine_stmt_4.f`

#### SUBROUTINE

- [x] `test/subroutine_1.f`
- [x] `test/subroutine_2.f`
- [ ] ⚠ DIFF      `test/subroutine_3.f`
- [ ] ❌ BUILD FAIL      `test/subroutine_4.f`
- [ ] ❌ BUILD FAIL      `test/subroutine_5.f`
- [ ] ❌ BUILD FAIL      `test/subroutine_6.f`
- [ ] ❌ BUILD FAIL      `test/subroutine_7.f`
- [ ] ⚠ DIFF      `test/subroutine_8.f`
- [ ] ❌ BUILD FAIL      `test/subroutine_9.f`
- [x] `test/subroutine_write_iunit.f`
- [x]     `test/subroutine_zero.f`

#### SUBROUTINE *

- [ ] ❌ BUILD FAIL      `test/sub_star.f`

#### SUBROUTINE 数组参数

- [x]     `test/sub_nums_size_capacity.f`

#### SUBROUTINE+FUNCTION

- [ ] ❌ BUILD FAIL      `test/sub_fun_1.f`
- [ ] ❌ BUILD FAIL      `test/sub_fun_3.f`


### 4.3 FUNCTION

#### FUNCTION 含I/O

- [ ] ❌ BUILD FAIL      `test/function_write.f`

#### FUNCTION 复数返回

- [ ] ❌ BUILD FAIL      `test/complex_func.f`

#### FUNCTION 多返回

- [ ] ❌ BUILD FAIL      `test/function_two_returns_1.f`
- [ ] ❌ BUILD FAIL      `test/function_two_returns_2.f`

#### FUNCTION 字符参数

- [ ] `test/char2function.f` (⏳ GFORTRAN)

#### FUNCTION 字符返回

- [ ] `test/character_func.f` (⏳ GFORTRAN)
- [ ] ❌ BUILD FAIL      `test/character_function.f`
- [ ] ❌ BUILD FAIL      `test/character_function_2.f`
- [ ] `test/character_function_3.f` (⏳ GFORTRAN)

#### FUNCTION 无参

- [ ] `test/function_no_arg.f` (⏳ GFORTRAN)
- [ ] ❌ CONVERT FAIL      `test/function_no_arg_with_common_in_expression.f`

#### FUNCTION 条件中

- [ ] ❌ BUILD FAIL    `test/func_in_if_cond.f`

#### FUNCTION 类型声明

- [ ] ❌ BUILD FAIL      `test/function_data_type_in_body.f`

#### FUNCTION 自调用

- [ ] ❌ BUILD FAIL      `test/function_calls_with_its_name_as_arg.f`

#### FUNCTION 返回字符

- [ ] ❌ BUILD FAIL      `test/return_char.f`


### 4.4 BLOCK DATA

#### BLOCK DATA

- [ ] ❌ BUILD FAIL      `test/blockdata_named.f`
- [ ] ❌ BUILD FAIL      `test/blockdata_unnamed.f`


### 4.5 ENTRY

#### ENTRY

- [x] `test/entry_and_format_label.f`
- [ ] ❌ BUILD FAIL      `test/entry_and_stmt.f`
- [ ] ❌ BUILD FAIL      `test/entry_data_hollerith_bug.f`
- [ ] `test/entry_fun_1.f` (⏳ GFORTRAN)
- [ ] ❌ BUILD FAIL      `test/entry_fun_2.f`
- [ ] ❌ CONVERT FAIL      `test/entry_fun_3.f`
- [ ] ⚠ DIFF      `test/entry_have_goto.f`
- [ ] ⚠ DIFF      `test/entry_sub_1.f`
- [ ] ⚠ DIFF      `test/entry_sub_2.f`
- [ ] ❌ BUILD FAIL      `test/entry_sub_3.f`


### 4.6 EXTERNAL

#### EXTERNAL 实参

- [ ] ❌ BUILD FAIL      `test/external_arg_function.f`
- [ ] ⚠ DIFF      `test/external_arg_layers.f`
- [ ] ❌ BUILD FAIL      `test/external_arg_non_const.f`
- [ ] ⚠ DIFF      `test/external_arg_pass_call.f`
- [ ] ⚠ DIFF      `test/external_arg_simple.f`
- [ ] ⚠ DIFF      `test/external_arg_subroutine.f`

#### 隐含EXTERNAL

- [ ] ⚠ DIFF      `test/implied_external_arg_sub.f`
- [ ] ⚠ DIFF      `test/implied_external_arg_sub_2.f`


### 4.7 INTRINSIC

#### INTRINSIC

- [ ] ❌ BUILD FAIL      `test/using_intrinsics.f`

#### 内建 AINT/ANINT

- [ ] ❌ BUILD FAIL      `test/intrinsics_anint.f`

#### 内建 IARGC

- [ ] `test/intrinsics_iargc_getarg.f` (⏳ GFORTRAN)

#### 内建 LOG10

- [x] `test/intrinsics_dlog10.f`

#### 内建 扩展

- [ ] `test/intrinsics_extra.f` (⏳ GFORTRAN)

#### 内建 遗留

- [ ] `test/intrinsics_legacy.f` (⏳ GFORTRAN)

#### 内建作实参

- [ ] ⚠ DIFF      `test/intrinsics_as_actual_arg.f`

#### 内建函数调用

- [x] `test/intrinsic_func_iand.f`
- [ ] ❌ BUILD FAIL      `test/intrinsic_func_ishft.f`
- [ ] ❌ BUILD FAIL      `test/intrinsic_func_ishft_2.f`
- [x] `test/intrinsic_with_data_type.f`


---

# Phase 5: 数据类型与声明

### 5.1 INTEGER

#### INTEGER 基本

- [x] `test/integer.f`

#### INTEGER 字符串

- [ ] ⚠ DIFF      `test/integer_str.f`

#### INTEGER*2

- [x] `test/integer_star_2_array.f`

#### INTEGER*8

- [ ] `test/addIntSize.f` (⏳ GFORTRAN)

#### INTEGER↔CHARACTER

- [ ] ❌ BUILD FAIL      `test/integer_character.f`
- [ ] `test/integer_eq_character.f` (⏳ GFORTRAN)


### 5.2 REAL

#### REAL

- [ ] ❌ CONVERT FAIL      `test/real_array_example.f`
- [x] `test/real_array_sum.f`
- [ ] `test/real_hollerith.f` (⏳ GFORTRAN)


### 5.3 DOUBLE PRECISION

#### DFLOAT

- [x] `test/dfloat.f`

#### DOUBLE PRECISION

- [x] `test/double_literal.f`
- [x] `test/dp_example.f`


### 5.4 COMPLEX

#### COMPLEX

- [ ] ❌ BUILD FAIL      `test/complex1.f`
- [ ] ❌ BUILD FAIL      `test/complex2.f`
- [ ] ⚠ DIFF      `test/complex3.f`

#### COMPLEX bug

- [ ] ❌ CONVERT FAIL      `test/complex_bug.f`

#### COMPLEX 参数

- [ ] ❌ CONVERT FAIL      `test/complex_arg_demo.f`

#### COMPLEX 基本

- [ ] ⚠ DIFF      `test/complex.f`
- [ ] ❌ CONVERT FAIL      `test/complex_basic.f90`

#### COMPLEX 比较

- [ ] ❌ CONVERT FAIL      `test/complex_compare_integer.f`

#### COMPLEX 示例

- [ ] ❌ CONVERT FAIL      `test/complex_example.f`

#### COMPLEX 表达式

- [ ] ❌ BUILD FAIL      `test/compex2realdouble.f`
- [ ] ❌ BUILD FAIL      `test/compexOP.f`
- [ ] ❌ CONVERT FAIL      `test/compexREAL.f`

#### COMPLEX 调用

- [ ] ❌ CONVERT FAIL      `test/complex_called.f`

#### COMPLEX→标量

- [ ] ❌ CONVERT FAIL      `test/complex_to_scalar.f`


### 5.5 LOGICAL

#### LOGICAL EQV/NEQV

- [x] `test/logical_eqv_neqv.f90`

#### LOGICAL 优先级

- [ ] ❌ CONVERT FAIL      `test/neqv_priority.f`

#### LOGICAL 基本

- [x] `test/logical_ops.f`

#### LOGICAL 运算

- [x] `test/logical_a_or_b.f`

#### LOGICAL*4

- [x] `test/logical_star_4.f`


### 5.6 CHARACTER

#### CHARACTER 基本

- [x]  `test/character_1_f90.f`

#### CHARACTER 常量

- [ ] `test/const_char2char.f` (⏳ GFORTRAN)

#### CHARACTER 数组

- [ ] ⚠ DIFF      `test/character_1_array_passing.f`
- [ ] ❌ BUILD FAIL      `test/character_array_in_common.f`

#### CHARACTER 比较

- [ ] `test/char_EQ_long.f` (⏳ GFORTRAN)

#### CHARACTER 赋值

- [ ] ⚠ DIFF      `test/character_assign.f`
- [ ] `test/character_assign_star1.f` (⏳ GFORTRAN)
- [ ] `test/character_assign_star1_f90.f` (⏳ GFORTRAN)
- [x] `test/character_assign_star2.f`

#### CHARACTER↔INTEGER

- [ ] `test/character_integer.f` (⏳ GFORTRAN)

#### 字符串+COMMON

- [x] `test/string_common_dims.f`

#### 字符串数组

- [ ] ❌ CONVERT FAIL      `test/string_array.f`
- [ ] `test/string_array_declarations.f` (⏳ GFORTRAN)
- [ ] `test/string_sub_array_passing.f` (⏳ GFORTRAN)

#### 字符串赋值

- [ ] ❌ BUILD FAIL      `test/string_assign_to_slice.f`


### 5.7 IMPLICIT

#### IMPLICIT

- [x] `test/implicit_integer_a.f`
- [x] `test/implicit_ranges.f`


### 5.8 PARAMETER

#### PARAMETER

- [ ] ⚠ DIFF      `test/parameter.f`
- [x] `test/parameter_0x.f`
- [ ] ❌ BUILD FAIL      `test/parameter_for_arg_and_cmn_dim.f`
- [ ] ❌ BUILD FAIL      `test/parameter_has_function.f`
- [x] `test/parameter_n.f`
- [ ] ❌ BUILD FAIL      `test/parameter_save.f`
- [ ] ⚠ DIFF  `test/parameter_save_common.f`
- [ ] ❌ CONVERT FAIL      `test/parameters_2.f`
- [ ] ⚠ DIFF  `test/parameters_recursive.f`
- [ ] ⚠ DIFF      `test/parameters_recursive_2.f`


### 5.9 DIMENSION

#### DIMENSION

- [ ] ❌ BUILD FAIL      `test/dimensions.f`


### 5.10 类型声明

#### 类型声明

- [x] `test/data_type_star.f`
- [ ] `test/data_types.f` (⏳ GFORTRAN)

#### 类型声明 DOC

- [ ] ❌ CONVERT FAIL      `test/doc_data_type_star.f`


### 5.11 KIND

#### KIND参数

- [ ] ❌ CONVERT FAIL      `test/kind_parameter.f90`

#### TYPE 关键词

- [x] `test/type.f`


---

# Phase 6: 存储与内存

### 6.1 COMMON

#### COMMON 变体

- [ ] ⚠ DIFF      `test/common_variants.f`

#### COMMON 命名冲突

- [ ] ⚠ DIFF      `test/common_name_clash.f`
- [ ] ⚠ DIFF      `test/common_name_clash_2.f`
- [ ] ❌ BUILD FAIL      `test/common_name_clash_3.f`

#### COMMON 基本

- [x] `test/common_0.f`
- [x] `test/common_1.f`
- [x] `test/common_2.f`
- [x] `test/common_3.f`
- [x] `test/common_4.f`
- [x] `test/common_5.f`
- [x] `test/commons_in_single_line.f`
- [ ] ❌ BUILD FAIL      `test/commonymous.f`

#### COMMON 多文件

- [x] `test/common_multifile_a.f`
- [ ] `test/common_multifile_b.f` (⏳ GFORTRAN)
- [ ] ⚠ DIFF      `test/common_multifile_layouts.f`

#### COMMON 符号名

- [ ] ⚠ DIFF      `test/common_symbol_names.f`

#### COMMON 间接

- [x] `test/main_cmn_indirect.f`

#### COMMON+BLOCKDATA

- [ ] ❌ BUILD FAIL      `test/common_blockdata_multifile.f`

#### COMMON+EQUIVALENCE

- [ ] ⚠ DIFF      `test/common_equivalence_1.f`
- [ ] ⚠ DIFF      `test/common_equivalence_2.f`
- [ ] ⚠ DIFF      `test/common_equivalence_3.f`
- [ ] ⚠ DIFF      `test/common_equivalence_4.f`
- [ ] ⚠ DIFF      `test/common_equivalence_5.f`
- [ ] ⚠ DIFF      `test/common_equivalence_simple_1.f`
- [ ] ⚠ DIFF      `test/common_equivalence_simple_2.f`
- [ ] ⚠ DIFF      `test/common_equivalence_simple_3.f`
- [ ] ⚠ DIFF      `test/common_equivalence_simple_4.f`
- [ ] ⚠ DIFF      `test/common_equivalence_simple_5.f`
- [ ] ❌ BUILD FAIL      `test/common_equivalence_simple_6.f`

#### COMMON+POINTER

- [ ] `test/common_pointer.f` (⏳ GFORTRAN)

#### COMMON+SAVE

- [ ] ❌ BUILD FAIL      `test/common_save_members.f`

#### COMMON=EQUIVALENCE名

- [ ] `test/comm_EQ_name.f` (⏳ GFORTRAN)


### 6.2 EQUIVALENCE

#### EQUIVALENCE 基本

- [ ] ❌ BUILD FAIL      `test/equivalence.f`
- [ ] ⚠ DIFF      `test/equivalence_01.f`
- [ ] ⚠ DIFF      `test/equivalence_02.f`
- [ ] ⚠ DIFF      `test/equivalence_03.f`
- [ ] ⚠ DIFF      `test/equivalence_04.f`
- [ ] ⚠ DIFF      `test/equivalence_05.f`
- [ ] `test/equivalence_06.f` (⏳ GFORTRAN)
- [ ] ⚠ DIFF      `test/equivalence_07.f`
- [ ] ⚠ DIFF      `test/equivalence_08.f`
- [ ] ⚠ DIFF      `test/equivalence_09.f`
- [ ] ⚠ DIFF      `test/equivalence_10.f`
- [ ] ⚠ DIFF      `test/equivalence_11.f`
- [ ] ⚠ DIFF      `test/equivalence_12.f`
- [ ] `test/equivalence_13.f` (⏳ GFORTRAN)
- [ ] `test/equivalence_14.f` (⏳ GFORTRAN)

#### EQUIVALENCE 混合类型

- [x] `test/equivalence_mixed.f`

#### EQUIVALENCE 重复

- [ ] ⚠ DIFF      `test/equivalence_repeated.f`

#### EQUIVALENCE+COMMON

- [x] `test/equivalence_with_common.f`

#### EQUIVALENCE+DATA

- [ ] ❌ BUILD FAIL      `test/equivalence_data.f`


### 6.3 SAVE

#### SAVE

- [x] `test/save_0.f`
- [x] `test/save_1.f`
- [x] `test/save_2.f`
- [x] `test/save_3.f`

#### SAVE+EQUIVALENCE

- [ ] ⚠ DIFF      `test/save_equivalence_1.f`


### 6.4 DATA

#### DATA BYTE

- [ ] ⚠ DIFF      `test/data_byte.f`

#### DATA 双精度

- [ ] ❌ BUILD FAIL      `test/data_double_from_double_and_float.f`

#### DATA 基本

- [x] `test/data_01.f`
- [x] `test/data_02.f`
- [x] `test/data_03.f`
- [x] `test/data_04.f`
- [x] `test/data_05.f`
- [x] `test/data_06.f`
- [ ] ⚠ DIFF     `test/data_07.f`
- [ ] `test/data_08.f` (⏳ GFORTRAN)
- [ ] `test/data_09.f` (⏳ GFORTRAN)
- [ ] `test/data_10.f` (⏳ GFORTRAN)
- [x] `test/data_11.f`
- [ ] ⚠ DIFF      `test/data_12.f`
- [ ] ⚠ DIFF      `test/data_13.f`
- [x] `test/data_14.f`
- [ ] ⚠ DIFF      `test/data_15.f`
- [ ] ❌ BUILD FAIL      `test/data_16.f`
- [ ] ❌ BUILD FAIL      `test/data_17.f`
- [ ] `test/data_18.f` (⏳ GFORTRAN)
- [ ] ❌ BUILD FAIL      `test/data_19.f`
- [ ] ⚠ DIFF      `test/data_20.f`
- [x] `test/data_21.f`
- [ ] ⚠ DIFF      `test/data_22.f`
- [ ] ⚠ DIFF      `test/data_23.f`
- [ ] ⚠ DIFF      `test/data_24.f`
- [ ] ⚠ DIFF      `test/data_25.f`
- [x] `test/data_26.f`
- [ ] `test/data_27.f` (⏳ GFORTRAN)
- [ ] ⚠ DIFF      `test/data_28.f`
- [ ] ⚠ DIFF      `test/data_29.f`
- [ ] ❌ BUILD FAIL      `test/data_30.f`
- [ ] ❌ BUILD FAIL      `test/data_31.f`
- [ ] ❌ BUILD FAIL      `test/data_32.f`

#### DATA 字符串

- [ ] ❌ BUILD FAIL      `test/data_string.f90`

#### DATA 字符串数组

- [ ] `test/data_str_arr.f` (⏳ GFORTRAN)

#### DATA 类型转换

- [ ] ⚠ DIFF      `test/data_trans.f`

#### DATA 隐含DO

- [ ] `test/data_implied_do.f` (⏳ GFORTRAN)

#### 声明+DATA

- [x] `test/decl_and_data.f`


---

# Phase 7: 控制流

### 7.1 GOTO / ASSIGN

#### ASSIGN语句

- [ ] ⚠ DIFF      `test/assign_goto.f`
- [ ] ⚠ DIFF      `test/assign_stmt_1.f`
- [ ] ⚠ DIFF      `test/assign_stmt_2.f`

#### GOTO 回跳

- [x] `test/goto_back.f`

#### GOTO 复杂

- [ ] ❌ BUILD FAIL      `test/goto_spaghetti.f`

#### GOTO 形式

- [ ] ❌ BUILD FAIL      `test/goto_forms.f`

#### GOTO 标签位置

- [ ] ❌ BUILD FAIL      `test/goto_target_before_else.f`

#### GOTO 跳出DO

- [x] `test/goto_last_do.f`

#### 计算GOTO

- [x] `test/goto_computed.f`

#### 语句+GOTO

- [ ] ❌ BUILD FAIL      `test/stmt_with_goto.f`

#### 赋值GOTO

- [ ] ⚠ DIFF      `test/goto_assigned_1.f`
- [ ] ❌ BUILD FAIL      `test/goto_assigned_2.f`


### 7.2 IF

#### IF 单行

- [x] `test/if_write.f`

#### IF 命名

- [x] `test/if_name_test.f`

#### IF 复杂

- [ ] ⚠ DIFF      `test/if_spaghetti.f`

#### IF-ELSE

- [x] `test/if_else_endif.f`

#### IF-ELSEIF

- [x] `test/if_elseif_else_endif.f`

#### IF-ENDIF

- [x] `test/if_endif.f`

#### 算术IF

- [ ] ⚠ DIFF      `test/if_arithmetic.f`
- [ ] ⚠ DIFF      `test/if_cond_if_arithmetic.f`


### 7.3 DO 循环

#### CYCLE/EXIT

- [x] `test/cycle_exit.f`

#### DO STEP

- [x] `test/dostep.f`

#### DO WHILE

- [ ] ❌ CONVERT FAIL      `test/do_while.f`

#### DO 变量传递

- [x] `test/do_variable_passed.f`

#### DO 嵌套

- [ ] ❌ CONVERT FAIL      `test/loop_do1.f`
- [ ] ❌ CONVERT FAIL      `test/loop_do2.f`

#### DO 无限

- [x] `test/do_infinite.f`

#### DO 标签

- [ ] ❌ BUILD FAIL      `test/do_label.f`

#### DO 空体

- [x] `test/do_empty.f90`

#### DO 索引

- [x] `test/do_ix_num.f`

#### DO-ENDDO

- [x] `test/do_enddo.f`

#### EXIT/CYCLE 命名

- [ ] ❌ CONVERT FAIL      `test/exit_cycle_named.f90`


### 7.4 STOP / PAUSE

#### PAUSE

- [ ] ❌ FAIL (timeout)      `test/pause.f`
- [ ] ❌ FAIL (timeout)      `test/pause_demo.f`

#### STOP

- [x] `test/stop_bare.f`
- [x] `test/stop_integer.f`
- [x] `test/stop_string.f`


### 7.5 SELECT CASE

#### CASE 变量名

- [ ] ❌ BUILD FAIL      `test/case_as_var.f`

#### SELECT CASE

- [ ] ❌ BUILD FAIL      `test/select_case.f90`
- [ ] ❌ BUILD FAIL      `test/select_case1.f`
- [ ] ❌ BUILD FAIL      `test/select_case2.f`
- [ ] ❌ BUILD FAIL      `test/select_case_example.f`

#### SELECT 嵌套

- [ ] ❌ BUILD FAIL      `test/nested_select_if_demo.f`


### 7.6 交替返回

#### 交替返回

- [ ] ⚠ DIFF      `test/alter_return_in_entry.f`
- [ ] ❌ BUILD FAIL      `test/alternate_return_3labels.f`
- [ ] ❌ BUILD FAIL      `test/alternate_return_mixed.f`
- [ ] ❌ BUILD FAIL      `test/alternate_return_save.f`


### 7.7 作用域

#### 作用域

- [x] `test/scopes_1.f`
- [x] `test/scopes_2.f`
- [x] `test/scopes_3.f`
- [x] `test/scopes_4.f`


### 7.8 递归

#### 递归子程序

- [ ] ❌ BUILD FAIL      `test/recursive_subroutine.f`
- [ ] `test/recursive_subroutine_f90.f90` (⏳ GFORTRAN)


---

# Phase 8: 数组操作

### 8.1 F77 数组

#### 3D数组

- [ ] ❌ BUILD FAIL      `test/triple_3d.f`
- [ ] ❌ BUILD FAIL      `test/triple_3d_common.f`

#### DOT_PRODUCT

- [ ] ❌ BUILD FAIL      `test/dot_product.f`

#### MATMUL

- [ ] ❌ BUILD FAIL      `test/matmul.f`
- [ ] ❌ CONVERT FAIL      `test/matmul_complex.f`
- [ ] ❌ BUILD FAIL      `test/matmul_real.f`

#### MAXVAL

- [x] `test/maxval.f`

#### TRANSPOSE

- [ ] ❌ BUILD FAIL      `test/transpose.f`

#### 切片

- [ ] ⚠ DIFF      `test/slice1.f`
- [ ] ❌ BUILD FAIL      `test/slice2.f`

#### 切片 开放范围

- [ ] ❌ BUILD FAIL      `test/slice_open_range.f`

#### 数组 假定大小

- [ ] ⚠ DIFF      `test/array_origin.f`

#### 数组 浮点

- [ ] ⚠ DIFF      `test/arr_float_2.f`

#### 数组+COMMON

- [ ] ⚠ DIFF      `test/array_in_common_startwith_0.f`

#### 数组+内建

- [ ] ❌ BUILD FAIL      `test/array_in_abs.f`

#### 数组传参

- [ ] ❌ BUILD FAIL      `test/passing_arrays.f`
- [ ] ❌ BUILD FAIL      `test/passing_arrays_2.f`

#### 数组元素赋值

- [x] `test/assign_to_array_elements.f`

#### 数组切片传参

- [ ] ❌ CONVERT FAIL      `test/pass_array_slice.f`

#### 数组声明

- [x]    `test/array_declaration_1.f`
- [x]    `test/array_declaration_2.f`
- [ ] ❌ BUILD FAIL      `test/array_declaration_3.f`

#### 数组示例

- [ ] ⚠ DIFF      `test/array_example.f`

#### 数组赋值

- [ ] ⚠ DIFF      `test/array_assign.f`

#### 数组运算

- [ ] ❌ BUILD FAIL      `test/array_operations.f`


### 8.2 F90 数组增强

#### ALLOCATABLE

- [ ] ❌ BUILD FAIL      `test/allocatable.f`

#### F90数组声明

- [ ] ⚠ DIFF      `test/f90_array.f`

#### FORALL

- [ ] `test/forall_construct.f90` (⏳ GFORTRAN)

#### RESHAPE

- [ ] `test/reshape.f90` (⏳ GFORTRAN)

#### WHERE

- [ ] ❌ CONVERT FAIL      `test/where_construct.f90`

#### 假定形状数组

- [ ] `test/assumed_shape_array.f90` (⏳ GFORTRAN)

#### 数组内建函数

- [ ] `test/array_intrinsics.f90` (⏳ GFORTRAN)

#### 数组切片

- [ ] `test/array_slice.f90` (⏳ GFORTRAN)

#### 数组整体运算

- [ ] `test/array_ops.f90` (⏳ GFORTRAN)

#### 数组构造器

- [ ] `test/array_constructor.f90` (⏳ GFORTRAN)

#### 自动数组

- [ ] ❌ CONVERT FAIL      `test/automatic_array.f90`


---

# Phase 9: 表达式与运算符

### 9.1 算术表达式

#### 2整型

- [x]    `test/2int.f`

#### 加法 实型

- [x] `test/add_reals.f`

#### 双精度+整型

- [x] `test/add_dp_integer.f`

#### 字符串加数

- [ ] ❌ BUILD FAIL      `test/str_addends_begin.f`

#### 字符串拼接

- [ ] ⚠ DIFF      `test/add_strings.f`

#### 字符串拼接 //

- [ ] ⚠ DIFF      `test/string_concat.f`

#### 字符串比较

- [ ] ❌ BUILD FAIL      `test/string_compare.f`

#### 字符串续行

- [ ] ❌ BUILD FAIL      `test/string_spanning_continuation_lines.f`

#### 常量表达式

- [ ] ❌ CONVERT FAIL      `test/const_expressions.f`
- [x] `test/const_expressions_2.f`

#### 整型字面量比较

- [ ] ⚠ DIFF      `test/int_literal_eq_int_literal.f`

#### 混合类型+

- [x] `test/add_real_integer.f`

#### 运算符综合

- [ ] ⚠ DIFF      `test/ops.f`


### 9.2 逻辑运算

#### 逻辑运算 .AND./.OR./.NOT.

- [x] `test/and.f`
- [x] `test/not.f`
- [x] `test/or.f`
- [x] `test/xor.f`


### 9.3 关系运算

#### 关系运算

- [ ] ❌ CONVERT FAIL      `test/equal_operands.f`


### 9.4 幂运算

#### 幂运算 **

- [x] `test/power.f`
- [x] `test/power_2.f`


---

# Phase 10: 内建函数

### 10.1 数学内建

#### ABS/SIGN/DIM/EXP

- [ ] `test/cabs.f` (⏳ GFORTRAN)
- [x] `test/dim.f`
- [ ] ❌ BUILD FAIL      `test/exp.f`
- [ ] ⚠ DIFF      `test/sign.f`

#### DIM+PARAMETER

- [x] `test/dim_with_parameter.f`

#### IDIM/DDIM

- [ ] `test/ddim.f` (⏳ GFORTRAN)
- [x] `test/idim.f`

#### MAX/MIN 系列

- [x] `test/dmax1.f`
- [x] `test/max0.f`
- [x] `test/max_op.f`
- [x] `test/min0.f`
- [x] `test/std_max.f`

#### MOD

- [x] `test/mod_integers.f`


### 10.2 三角函数

#### 三角函数

- [ ] `test/atan2.f` (⏳ GFORTRAN)
- [x]      `test/atand.f`
- [x]      `test/cosd.f`
- [ ] ⚠ DIFF      `test/sind.f`

#### 双曲函数

- [ ] ❌ CONVERT FAIL      `test/cosh.f`

#### 双精度三角函数

- [x] `test/dcos.f`
- [x] `test/dsin_example.f`
- [x]      `test/dtanh.f`

#### 复数数学函数

- [ ] ❌ CONVERT FAIL      `test/ccos.f`
- [ ] ⚠ DIFF      `test/cexp.f`
- [ ] ❌ CONVERT FAIL      `test/clog.f`
- [ ] ❌ CONVERT FAIL      `test/csqrt.f`


### 10.3 字符串内建

#### 字符串内建

- [x] `test/adjustl.f`
- [ ] ❌ BUILD FAIL      `test/adjustr.f`
- [ ] ❌ BUILD FAIL      `test/len_trim.f`
- [ ] ⚠ DIFF      `test/trim.f`


### 10.4 位操作内建

#### IEOR/字符串操作

- [ ] ❌ CONVERT FAIL      `test/fem_ieor.f`
- [x]      `test/fem_str_operator.f`

#### 位操作内建

- [x] `test/btest.f`
- [ ] ❌ CONVERT FAIL      `test/iand.f`
- [ ] ❌ BUILD FAIL      `test/ibclr.f`
- [ ] ❌ BUILD FAIL      `test/ibset.f`
- [x] `test/ieor.f`
- [x] `test/ior.f`


### 10.5 类型转换内建

#### 类型转换内建

- [ ] ❌ BUILD FAIL      `test/comp_to_real.f`
- [ ] ❌ CONVERT FAIL      `test/conjg.f`
- [ ] `test/dcmplx.f` (⏳ GFORTRAN)
- [ ] `test/dimag.f` (⏳ GFORTRAN)
- [ ] `test/dint.f` (⏳ GFORTRAN)
- [ ] `test/dreal.f` (⏳ GFORTRAN)
- [x] `test/ifix.f`
- [ ] ❌ CONVERT FAIL      `test/imag.f`
- [ ] ❌ BUILD FAIL      `test/toreal.f`


### 10.6 杂项内建

#### TRANSFER

- [ ] ❌ BUILD FAIL      `test/transfer1.f`
- [ ] ❌ BUILD FAIL      `test/transfer2.f`
- [ ] ❌ BUILD FAIL      `test/transfer3.f`
- [ ] ❌ BUILD FAIL      `test/transfer_with_literal.f`

#### 杂项内建

- [x] `test/ceiling.f`
- [x]      `test/erf.f`
- [ ] ❌ BUILD FAIL      `test/errno.f`
- [x] `test/floor.f`
- [ ] ❌ BUILD FAIL      `test/huge.f`

#### 特殊内建

- [x] `test/msig.f`
- [ ] `test/sbut11.f` (⏳ GFORTRAN)
- [ ] ❌ BUILD FAIL      `test/sf.f`

#### 系统内建

- [ ] ⚠ DIFF      `test/loc.f`
- [ ] ⚠ DIFF      `test/random_number.f`
- [ ] ❌ BUILD FAIL      `test/sizeof.f`
- [x] `test/time.f`
- [ ] `test/wall_time.f` (⏳ GFORTRAN)


---

# Phase 11: 特殊语法与非标准扩展

### 11.1 Cray Pointer

#### Cray Pointer

- [ ] `test/cray_f90_pointer_mix.f90`
- [ ] ⚠ DIFF      `test/cray_pointer1.f`
- [ ] ❌ BUILD FAIL      `test/cray_pointer2.f`
- [ ] ⚠ DIFF      `test/cray_pointer3.f`
- [ ] ❌ BUILD FAIL      `test/cray_pointer4.f`
- [ ] ❌ BUILD FAIL      `test/cray_pointer5.f`
- [ ] ❌ BUILD FAIL      `test/cray_pointer6.f`
- [ ] ❌ BUILD FAIL      `test/cray_pointer_basic.f`
- [ ] ⚠ DIFF      `test/cray_pointer_common.f`
- [ ] ⚠ DIFF      `test/cray_pointer_common_equivalence.f`
- [ ] `test/cray_pointer_equivalence.f`

#### Cray Pointer 传参

- [ ] `test/passing_cray.f` (⏳ GFORTRAN)

#### Cray Pointer 修改

- [ ] `test/point_chage.f` (⏳ GFORTRAN)

#### Cray Pointer 双精度

- [ ] `test/pointer_with_double_precision.f` (⏳ GFORTRAN)

#### Pointee 边缘

- [ ] `test/pointee_character.f` (⏳ GFORTRAN)
- [ ] `test/pointee_undeclared.f` (⏳ GFORTRAN)


### 11.2 F90 指针

#### F90 POINTER 操作

- [ ] ❌ BUILD FAIL      `test/f90_pointer_allocate.f`
- [ ] ⚠ DIFF      `test/f90_pointer_associate.f`
- [ ] ❌ BUILD FAIL      `test/f90_pointer_deallocate.f`
- [ ] ❌ BUILD FAIL      `test/f90_pointer_nullify.f`
- [ ] ⚠ DIFF      `test/f90_pointer_slice.f`

#### F90 POINTER/TARGET

- [ ] ❌ BUILD FAIL      `test/pointer_target.f90`


### 11.3 Hollerith / 十六进制 / BOZ

#### BOZ

- [ ] `test/boz.f` (⏳ GFORTRAN)

#### Hollerith

- [ ] `test/hollerith.f` (⏳ GFORTRAN)
- [ ] ⚠ DIFF      `test/hollerith_data.f`
- [ ] ❌ BUILD FAIL      `test/hollerith_data2.f`
- [ ] ❌ BUILD FAIL      `test/hollerith_disruptor.f`
- [ ] `test/hollerith_literal.f` (⏳ GFORTRAN)
- [ ] ❌ BUILD FAIL      `test/hollerith_repeat.f`
- [ ] ⚠ DIFF      `test/hollerith_space.f`

#### 十六进制

- [ ] `test/hexadecimal.f` (⏳ GFORTRAN)


### 11.4 实参/形参不匹配

#### 参数不匹配 其他

- [ ] ❌ BUILD FAIL      `test/mismatch_args.f`

#### 参数数量不匹配

- [ ] `test/param_mismatch.f` (⏳ GFORTRAN)

#### 实参/形参不匹配

- [ ] `test/arg_mismatch_external.f` (⏳ GFORTRAN)
- [ ] ❌ BUILD FAIL      `test/arg_mismatch_extra.f`
- [ ] ❌ BUILD FAIL      `test/arg_mismatch_fewer.f`
- [ ] ⚠ DIFF      `test/arg_mismatch_kind.f`
- [ ] ❌ BUILD FAIL      `test/arg_mismatch_scalar_array.f`
- [ ] ❌ BUILD FAIL      `test/arg_mismatch_string.f`
- [ ] ⚠ DIFF      `test/arg_mismatch_type.f`

#### 缺少参数

- [ ] ❌ BUILD FAIL      `test/lack_para.f`


### 11.5 动态参数

#### 动态参数

- [ ] ⚠ DIFF      `test/dynamic_parameters_1.f`
- [x] `test/dynamic_parameters_2.f`
- [ ] ❌ CONVERT FAIL      `test/dynamic_parameters_3.f`
- [ ] ❌ BUILD FAIL      `test/dynamic_parameters_4.f`
- [ ] ⚠ DIFF      `test/dynamic_parameters_5.f`


---

# Phase 12: F90 模块系统

### 12.1 MODULE / USE

#### F90 多模块

- [ ] ❌ BUILD FAIL      `test/f90_module1.f90`
- [ ] ❌ BUILD FAIL      `test/f90_module2.f90`
- [ ] ❌ BUILD FAIL      `test/f90_module3.f90`
- [ ] ❌ CONVERT FAIL      `test/f90_module_for_each_entry.f90`

#### MODULE PRIVATE/PUBLIC

- [ ] ❌ BUILD FAIL      `test/module_access.f90`

#### MODULE 基本

- [ ] ❌ BUILD FAIL      `test/module_simple.f90`

#### MODULE+CONTAINS

- [ ] ❌ BUILD FAIL      `test/module_contains.f90`

#### USE

- [ ] ⚠ DIFF      `test/use_module.f`

#### USE ONLY

- [ ] ❌ BUILD FAIL      `test/module_use_only.f90`

#### USE 重命名

- [ ] ❌ BUILD FAIL      `test/module_use_rename.f90`


### 12.2 派生类型

#### F90 STRUCT

- [ ] ❌ CONVERT FAIL      `test/f90_struct.f`

#### SEQUENCE TYPE

- [ ] ❌ BUILD FAIL      `test/sequence_type.f90`

#### STRUCTURE/RECORD

- [ ] `test/structure_record.f90` (⏳ GFORTRAN)

#### 派生类型 基本

- [ ] `test/derived_type.f90` (⏳ GFORTRAN)

#### 派生类型 嵌套

- [ ] ❌ CONVERT FAIL      `test/derived_type_nested.f90`

#### 派生类型 默认初始化

- [ ] ❌ BUILD FAIL      `test/derived_type_default_init.f90`


### 12.3 F90 声明增强

#### F90 CHARACTER

- [ ] ❌ BUILD FAIL      `test/f90_character_dim_and_size.f90`

#### F90 初始化数据对象

- [ ] ❌ BUILD FAIL      `test/f90_initialized_data_objects.f90`

#### F90 声明初始化

- [ ] ⚠ DIFF      `test/f90_assign_at_declare.f`

#### F90 多属性声明

- [ ] ⚠ DIFF      `test/f90_multi_attribute.f90`
- [ ] ⚠ DIFF      `test/f90_multi_attribute2.f90`

#### F90 字符声明初始化

- [ ] ⚠ DIFF      `test/f90_assign_char_at_decl.f90`

#### F90 数组声明初始化

- [ ] ⚠ DIFF      `test/f90_assign_array_at_decl.f90`
- [ ] ⚠ DIFF      `test/f90_assign_character_array_at_decl.f90`

#### VOLATILE

- [ ] ❌ CONVERT FAIL      `test/volatile.f90`


### 12.4 F90 自由格式

#### F90 .NE. token

- [x] `test/f90_ne_token.f`

#### F90 分号

- [x] `test/f90_semicolon.f90`
- [x] `test/semicolon.f90`

#### F90 分隔行

- [x] `test/f90_seperate_line.f90`

#### F90 多行字符串

- [x] `test/f90_multi_line_string.f90`

#### F90 多行续行

- [ ] ⚠ DIFF      `test/f90_multi_lines_sub_name.f90`

#### F90 注释

- [ ] ⚠ DIFF      `test/f90_line_breaker_and_comment.f90`

#### F90 自由格式

- [ ] ❌ BUILD FAIL      `test/f90_no_head_space.f90`


### 12.5 F90 I/O 增强

#### F90 OPEN

- [ ] ⚠ DIFF      `test/f90_open_pad.f90`


### 12.6 F90 过程增强

#### CONTAINS

- [ ] ❌ BUILD FAIL      `test/contains_conflict_name.f`
- [ ] `test/contains_func_in_func.f` (⏳ GFORTRAN)
- [ ] ❌ BUILD FAIL      `test/contains_func_in_if.f`
- [ ] ❌ BUILD FAIL      `test/contains_func_in_sub.f`
- [ ] ❌ BUILD FAIL      `test/contains_func_in_sub2.f`
- [ ] `test/contains_sub_in_func.f` (⏳ GFORTRAN)
- [ ] ⚠ DIFF      `test/contains_sub_in_if.f`
- [ ] ❌ BUILD FAIL      `test/contains_sub_in_if2.f`
- [ ] ⚠ DIFF      `test/contains_sub_in_if_loc.f`
- [ ] ❌ BUILD FAIL      `test/contains_sub_in_sub.f`
- [ ] ❌ BUILD FAIL      `test/contains_sub_in_sub2.f`

#### ELEMENTAL

- [ ] ❌ BUILD FAIL      `test/elemental_function.f90`

#### F90 函数含CONTAINS

- [ ] ❌ BUILD FAIL      `test/f90_func_contains_func.f90`

#### GENERIC

- [ ] ⚠ DIFF      `test/generic_interface.f90`

#### INTENT

- [ ] `test/intent_attribute.f90` (⏳ GFORTRAN)

#### INTERFACE

- [ ] ❌ BUILD FAIL      `test/interface.f`

#### INTERFACE块

- [ ] ❌ BUILD FAIL      `test/interface_block.f90`

#### OPERATOR重载

- [ ] ❌ CONVERT FAIL      `test/operator_overload.f90`

#### OPTIONAL

- [ ] ❌ BUILD FAIL      `test/optional_arg.f90`

#### PURE

- [ ] ❌ BUILD FAIL      `test/pure_function.f90`

#### 内部过程

- [ ] ❌ BUILD FAIL      `test/internal_procedure.f90`

#### 重载

- [ ] ❌ BUILD FAIL      `test/overload.f`


---

# Phase 13: 杂项

### 13.1 杂项测试

#### CALL AMIN1

- [x] `test/call_amin1_para.f`

#### CALL Fortran或

- [ ] ❌ CONVERT FAIL      `test/call_fortran_or_para.f`

#### CALL MATMUL

- [ ] ❌ BUILD FAIL      `test/call_matmul_para.f`

#### CALL MOD

- [x] `test/call_mod.f`

#### CALL 函数指针

- [ ] `test/call_func_var_pointer.f` (⏳ GFORTRAN)

#### CALL 循环

- [x]    `test/call_wloop_para.f`

#### CALL 无返回值函数

- [ ] `test/call_no_var_func.f` (⏳ GFORTRAN)

#### CALL 网格

- [ ] ❌ CONVERT FAIL      `test/call_grids3_para.f`

#### INCLUDE

- [ ] `test/include.f` (⏳ GFORTRAN)

#### INCLUDE 测试

- [ ] ⚠ DIFF      `test/include_test.f`

#### Tab综合征

- [ ] ⚠ DIFF      `test/tab_syndrome.f`

#### 传参 字符

- [ ] ⚠ DIFF      `test/pass_character.f`

#### 传参 整型→字符

- [x] `test/pass_int_for_char.f`

#### 依赖环

- [ ] ❌ BUILD FAIL      `test/dependency_cycle.f`

#### 分号

- [x]     `test/semicolon_example.f`

#### 分隔行

- [ ] ⚠ DIFF      `test/seperate_line.f`

#### 初始化示例

- [ ] ⚠ DIFF      `test/init_example.f`

#### 合并声明

- [ ] ⚠ DIFF      `test/combine_decl_1.f`

#### 向量差

- [ ] ❌ CONVERT FAIL      `test/vector_difference.f`

#### 声明位置

- [ ] ❌ BUILD FAIL      `test/decl_before_if.f`

#### 常量分析

- [x] `test/const_analysis_1.f`
- [x] `test/const_analysis_2.f`

#### 整型初始化

- [ ] ⚠ DIFF      `test/int_initialized_of_long.f`

#### 文件输入

- [ ] ⚠ DIFF      `test/getfilein.f`

#### 未用参数

- [x] `test/unused_arg_implicit_none.f`
- [x] `test/unused_args.f`

#### 标识符

- [x]     `test/identifier_lack.f`
- [ ] ❌ CONVERT FAIL      `test/identifier_prefix.f`

#### 注释

- [ ] ❌ BUILD FAIL      `test/comments.f`

#### 混淆变量名

- [x] `test/confusing_var_names.f`

#### 语句函数

- [ ] `test/statement_function.f` (⏳ GFORTRAN)

#### 转换配方

- [ ] ⚠ DIFF      `test/conv_recipe.f`

#### 长行

- [ ] ❌ BUILD FAIL      `test/long_lines.f`


### 13.2 未分类

#### 未分类

- [x] `test/RealFem.f`
- [ ] ❌ BUILD FAIL      `test/SizeAndSize.f`
- [ ] ❌ BUILD FAIL      `test/dmaxANDdmint.f`
- [ ] ❌ CONVERT FAIL      `test/double2compexdouble.f`
- [ ] ❌ BUILD FAIL      `test/fem_str_operator1.f`
- [x] `test/invalidOctalDigit.f`
- [ ] ❌ BUILD FAIL      `test/param_with_bracket.f`
- [ ] ⚠ DIFF      `test/passing_const_var.f`
- [ ] ❌ BUILD FAIL      `test/passing_strings.f`
- [ ] `test/sizeRev.f` (⏳ GFORTRAN)
- [ ] `test/strings_size_dim.f` (⏳ GFORTRAN)
- [ ] `test/strings_size_dim_data.f` (⏳ GFORTRAN)


---

# 附录：黑名单排除项（不纳入开发）

## gfortran 黑名单（ifort专有语法，gfortran不支持）

- ⊘ `test/addIntSize.f`
- ⊘ `test/arg_mismatch_external.f`
- ⊘ `test/array_constructor.f90`
- ⊘ `test/array_intrinsics.f90`
- ⊘ `test/array_ops.f90`
- ⊘ `test/array_slice.f90`
- ⊘ `test/assumed_shape_array.f90`
- ⊘ `test/atan2.f`
- ⊘ `test/boz.f`
- ⊘ `test/cabs.f`
- ⊘ `test/call_func_var_pointer.f`
- ⊘ `test/call_no_var_func.f`
- ⊘ `test/char2function.f`
- ⊘ `test/char_EQ_long.f`
- ⊘ `test/character_assign_star1.f`
- ⊘ `test/character_assign_star1_f90.f`
- ⊘ `test/character_func.f`
- ⊘ `test/character_function_3.f`
- ⊘ `test/character_integer.f`
- ⊘ `test/comm_EQ_name.f`
- ⊘ `test/common_multifile_b.f`
- ⊘ `test/common_pointer.f`
- ⊘ `test/const_char2char.f`
- ⊘ `test/contains_func_in_func.f`
- ⊘ `test/contains_sub_in_func.f`
- ⊘ `test/data_08.f`
- ⊘ `test/data_09.f`
- ⊘ `test/data_10.f`
- ⊘ `test/data_18.f`
- ⊘ `test/data_27.f`
- ⊘ `test/data_implied_do.f`
- ⊘ `test/data_str_arr.f`
- ⊘ `test/data_types.f`
- ⊘ `test/dcmplx.f`
- ⊘ `test/ddim.f`
- ⊘ `test/derived_type.f90`
- ⊘ `test/dimag.f`
- ⊘ `test/dint.f`
- ⊘ `test/dreal.f`
- ⊘ `test/entry_fun_1.f`
- ⊘ `test/equivalence_06.f`
- ⊘ `test/equivalence_13.f`
- ⊘ `test/equivalence_14.f`
- ⊘ `test/forall_construct.f90`
- ⊘ `test/format_pe.f`
- ⊘ `test/function_no_arg.f`
- ⊘ `test/hexadecimal.f`
- ⊘ `test/hollerith.f`
- ⊘ `test/hollerith_literal.f`
- ⊘ `test/include.f`
- ⊘ `test/integer_eq_character.f`
- ⊘ `test/intent_attribute.f90`
- ⊘ `test/intrinsics_extra.f`
- ⊘ `test/intrinsics_iargc_getarg.f`
- ⊘ `test/intrinsics_legacy.f`
- ⊘ `test/open_pad_iostat.f`
- ⊘ `test/open_recl_direct.f`
- ⊘ `test/param_mismatch.f`
- ⊘ `test/passing_cray.f`
- ⊘ `test/point_chage.f`
- ⊘ `test/pointee_character.f`
- ⊘ `test/pointee_undeclared.f`
- ⊘ `test/pointer_with_double_precision.f`
- ⊘ `test/read_fmt_double.f`
- ⊘ `test/read_i.f`
- ⊘ `test/read_unformatted_str_arr.f`
- ⊘ `test/real_hollerith.f`
- ⊘ `test/recursive_subroutine_f90.f90`
- ⊘ `test/reshape.f90`
- ⊘ `test/sbut11.f`
- ⊘ `test/sizeRev.f`
- ⊘ `test/statement_function.f`
- ⊘ `test/string_array_declarations.f`
- ⊘ `test/string_sub_array_passing.f`
- ⊘ `test/strings_size_dim.f`
- ⊘ `test/strings_size_dim_data.f`
- ⊘ `test/structure_record.f90`
- ⊘ `test/wall_time.f`
- ⊘ `test/write_double.f`
- ⊘ `test/write_extra_parentheses.f`
- ⊘ `test/write_fmt_double.f`
- ⊘ `test/write_stmt_1.f`

## diff 黑名单（交互式I/O等基本设定差异）

- ⊘ `test/read_fmt_real.f`
- ⊘ `test/read_fmt_slash.f`
- ⊘ `test/read_fmt_string.f`
- ⊘ `test/read_fmt_x.f`
- ⊘ `test/read_format.f`
- ⊘ `test/read_lines.f`
- ⊘ `test/read_star_integer.f`

## convert 黑名单


## build 黑名单
