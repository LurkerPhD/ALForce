# DeepF2C 测试驱动开发计划

> **基线**: 所有非黑名单测试。**黑名单**（`gfortran`/`convert`/`build`/`diff`）不纳入开发。
> **验证方式**: `python run.py` 全Phase PASS则勾选。**输出特性优先级最高**（PASS依赖输出对比）。

**状态标记**: ⊘ EXCLUDED（黑名单排除） | ⏳ BLOCKED（gfortran黑名单，待ifort验证） | `[ ]` 未通过 | `[x]` 已PASS

---

## 全量测试状态 (2026-06-10 基线)

### 新增FIX (迭代中)
| 测试 | 状态 | 说明 |
|------|------|------|
| do_ix_num | ✅ PASS | PARAMETER initial_value 在声明合并中保留 |
| data_06 | ✅ PASS | COMMON DATA 优先级: PROGRAM > SUBROUTINE |
| dp_example | ✅ PASS | PARAMETER 显式类型 (INTEGER) 正确传递给 constexpr |
| power | ✅ PASS | `**` 运算符 vs 一元 `-` 优先级: `-1.3**2` = `-(1.3**2)` |
| logical_eqv_neqv | ✅ PASS | IO 列表中完整表达式解析(`(a.and.b).eqv..false.`) |
| logical_ops | ✅ PASS | f2c_logical 运算符(!/&&/||/==/!=) + T/F 格式输出 |
| save_2 | ✅ PASS | SAVE 变量 static 存储 + parser 正确解析 SAVE 变量列表 |
| const_analysis_2 | ✅ PASS | 格式`(i2)`溢出时输出`**` |
| dynamic_parameters_2 | ✅ PASS | PARAMETER+COMMON 数组联合 |
| decl_and_data | ✅ PASS | 声明内联初始化`INTEGER var / 321 /` + Hollerith`4HPOOL` |
| const_expressions_2 | ✅ PASS | PARAMETER 表达式链(隐式类型 I-N → INTEGER) |
| character_assign_star2 | ✅ PASS | CHARACTER PARAMETER `f2c_string<N>` 正确输出 |
| and | ✅ PASS | 位运算内建函数 AND → `f2c::f2c_and` |
| or | ✅ PASS | 位运算内建函数 OR → `f2c::f2c_or` |
| not | ✅ PASS | 位运算内建函数 NOT → `f2c::f2c_not` |
| xor | ✅ PASS | IO列表内建函数inline调用修复 |

| 类别 | 数量 |
|------|------|
| **PASS** | **154** |
| **DIFF** (输出对比不一致) | **121** |
| **BUILD FAIL** (C++编译失败) | **259** |
| **CONVERT FAIL** (转换失败) | **137** |
| **黑名单 (gfortran)** | **82** |
| **总计** | ~726 (含多文件) |

### PASS (127个)
```
RealFem, add_dp_integer, add_real_integer, add_reals, assign_to_array_elements,
and, backspace, btest, call_amin1_para, call_mod, character_1_f90,
comment_out_of_function, common_0, common_1, common_2, common_3, common_4, common_5,
common_multifile_a, commons_in_single_line, confusing_var_names, const_analysis_1,
cycle_exit, data_01, data_02, data_03, data_04, data_05, data_07, data_11, data_14,
data_21, data_type_star, dcos, dfloat, do_empty, do_enddo, do_infinite,
do_variable_passed, dostep, double_literal, dsin_example, entry_and_format_label,
equivalence_mixed, equivalence_with_common, f90_multi_line_string, f90_ne_token,
f90_semicolon, f90_seperate_line, flush, flush_intrinsic, format_nested,
format_quote_syndrome, format_stmt_1, format_str_blank_str, format_used_twice,
func_in_if_cond, goto_back, goto_computed, goto_last_do, idim, if_else_endif,
if_elseif_else_endif, if_endif, if_name_test, if_write, ifix, implicit_integer_a,
implicit_ranges, implied_program, implied_trailing_program, integer,
integer_star_2_array, intrinsic_with_data_type, intrinsics_dlog10, invalidOctalDigit,
label_format, logical_a_or_b, logical_star_4, main_cmn_indirect, max0, max_op,
maxval, min0, mod_integers, msig, non_advancing_io, open_blank, open_write_read,
open_write_read_2, pass_int_for_char, power_2, read_end, read_end_err,
real_array_sum, rewind, save_0, save_1, save_3, scopes_1, scopes_2, semicolon,
std_max, stop_bare, stop_integer, stop_string, string_common_dims, subroutine_1,
subroutine_2, subroutine_write_iunit, time, type, unused_arg_implicit_none,
unused_args, write_1, write_advance, write_err, write_format_with_colon,
write_implied_do_1, write_implied_do_2, write_implied_do_3, write_implied_do_4,
write_implied_do_5, write_internal_file, write_internal_file_3, write_pow,
write_real, write_star
```

### DIFF (121个 - 输出不一致)
```
alter_return_in_entry, arg_mismatch_kind, arg_mismatch_type, arr_float_2,
assign_goto, assign_stmt_1, assign_stmt_2, character_assign_star2, combine_decl_1,
common_equivalence_1~5, common_equivalence_simple_1/2/4/5,
common_multifile_layouts, common_name_clash, common_name_clash_2,
common_symbol_names, common_variants, const_analysis_2, const_expressions_2,
contains_sub_in_if, data_06, data_12, data_13, data_15, data_20, data_22~26,
data_28, data_29, data_byte, data_trans, decl_and_data, do_ix_num, dp_example,
dynamic_parameters_2, entry_have_goto, entry_sub_1, entry_sub_2,
equivalence_01~05/07~12, external_arg_layers, external_arg_pass_call,
external_arg_subroutine, f90_assign_array_at_decl, f90_assign_at_declare,
f90_assign_char_at_decl, f90_character_dim_and_size, f90_line_breaker_and_comment,
f90_multi_attribute, f90_multi_attribute2, f90_multi_lines_sub_name, flush_external,
format, formats, generic_interface, getfilein, goto_assigned_1, hollerith_data,
hollerith_space, if_arithmetic, if_cond_if_arithmetic, if_spaghetti,
implied_external_arg_sub, implied_external_arg_sub_2, include_test, init_example,
inquire_extended, inquire_opened, int_initialized_of_long, int_literal_eq_int_literal,
integer_str, logical_eqv_neqv, logical_ops, multi_common, open_chain, open_delim,
open_position_action, open_status, parameter_0x, parameter_for_arg_and_cmn_dim,
parameter_has_function, parameter_n, pass_character, passing_const_var, power,
random_number, read_fmt_past_end_of_line, read_iostat_from_file, read_rec_iostat,
save_2, seperate_line, slice2, subroutine_9, tab_syndrome, unformatted_experiments,
write_cref, write_internal_file_4, write_iostat, write_name,
write_read_end_err_implied_do, write_read_unformatted, write_star_real_star_4,
write_star_real_star_8
```

### BUILD FAIL (259个 - C++编译失败)
```
2int, SizeAndSize, add_strings, adjustl, adjustr, allocatable,
alternate_return_3labels/mixed/save, arg_mismatch_extra/fewer/scalar_array/string,
array_assign, array_declaration_1/2/3, array_example, array_in_abs, array_operations,
array_origin, atand, blockdata_named/unnamed, call_matmul_para,
call_subroutine_stmt_2/3/4, call_wloop_para, case_as_var, ceiling, cexp,
character_1_array_passing, character_array_in_common, character_assign,
character_function, character_function_2, comments, common_blockdata_multifile,
common_equivalence_simple_6, common_name_clash_3, common_save_members, commonymous,
comp_to_real, compex2realdouble, compexOP, complex, complex1/2/3, complex_func,
const_expressions, contains_conflict_name, contains_func_in_if,
contains_func_in_sub/sub2, contains_sub_in_if2, contains_sub_in_if_loc,
contains_sub_in_sub/sub2, conv_recipe, cosd, cray_pointer1~6, cray_pointer_basic,
cray_pointer_common, cray_pointer_common_equivalence, data_16/17/19/30/31/32,
data_double_from_double_and_float, data_string, decl_before_if, dependency_cycle,
derived_type_default_init, dim, dim_with_parameter, dimensions, direct_io1/2, dmax1,
dmaxANDdmint, do_label, dot_product, dtanh, dynamic_parameters_1/4/5,
elemental_function, entry_and_stmt, entry_data_hollerith_bug, entry_fun_2, entry_sub_3,
equivalence, equivalence_data, equivalence_repeated, erf, errno, exp,
external_arg_function, external_arg_non_const, external_arg_simple, f90_array,
f90_assign_character_array_at_decl, f90_func_contains_func,
f90_initialized_data_objects, f90_module1/2/3, f90_no_head_space, f90_open_pad,
f90_pointer_allocate/associate/deallocate/nullify/slice, fem_str_operator,
fem_str_operator1, floor, format_escape, function_calls_with_its_name_as_arg,
function_data_type_in_body, function_two_returns_1/2, function_write, goto_assigned_2,
goto_forms, goto_spaghetti, goto_target_before_else, hollerith_data2,
hollerith_disruptor, hollerith_repeat, huge, ibclr, ibset, identifier_lack, ieor,
inquire, integer_character, interface, interface_block, internal_procedure,
intrinsic_func_iand/ishft/ishft_2, intrinsics_anint, intrinsics_as_actual_arg, ior,
lack_para, len_trim, loc, long_lines, matmul, matmul_real, mismatch_args,
module_access, module_contains, module_simple, module_use_only, module_use_rename,
namelist, namelist_f90, nested_select_if_demo, openFile, open_action,
open_position, open_replace, ops, optional_arg, overload, param_with_bracket,
parameter, parameter_save, parameter_save_common, parameters_recursive,
parameters_recursive_2, passing_arrays, passing_arrays_2, passing_strings,
pointer_target, print, pure_function, read_char_to_integer, read_end_empty,
read_end_err_star_double, read_err, read_implied_do_1, read_iostat_end_err_1/2,
read_iostat_from_string, read_star, read_star_empty, read_star_integer,
read_star_print_star, read_test_1, read_test_1_iostat, read_test_2, read_test_3,
recursive_subroutine, return_char, save_equivalence_1, scopes_3/4,
select_case, select_case1/2, select_case_example, semicolon_example, sequence_type,
sf, sign, sind, sizeof, slice1, slice_open_range, stmt_with_goto, str_addends_begin,
stream_io, string_assign_to_slice, string_compare, string_concat,
string_spanning_continuation_lines, sub_fun_1/3, sub_nums_size_capacity, sub_star,
subroutine_3/4/5/6/7/8, subroutine_zero, sum, toreal, transfer1/2/3,
transfer_with_literal, transpose, trim, triple_3d, triple_3d_common, use_module,
using_intrinsics, write, write_format, write_internal_file_2
```

### CONVERT FAIL (137个 - 转换/解析失败)
```
addIntSize, arg_mismatch_external, array_constructor, array_in_common_startwith_0,
array_intrinsics, array_ops, array_slice, assumed_shape_array, atan2,
automatic_array, boz, cabs, call_fortran_or_para, call_func_var_pointer,
call_grids3_para, calling_conversion_check, ccos, clog, common_equivalence_simple_3,
compexREAL, complex_arg_demo, complex_basic, complex_bug, complex_called,
complex_compare_integer, complex_example, complex_to_scalar, conjg, cosh,
cray_f90_pointer_mix, cray_pointer_equivalence, csqrt, derived_type_nested, do_while,
doc_data_type_star, double2compexdouble, dynamic_parameters_3, entry_fun_3,
equal_operands, exit_cycle_named, f90_module_for_each_entry, f90_struct, fem_ieor,
function_no_arg_with_common_in_expression, iand, identifier_prefix, imag,
kind_parameter, loop_do1/2, matmul_complex, neqv_priority, operator_overload,
parameters_2, pass_array_slice, real_array_example, string_array, vector_difference,
volatile, where_construct, comm_EQ_name, common_pointer, const_char2char,
contains_func_in_func, contains_sub_in_func, data_08/09/10, entry_fun_1, entry_fun_4,
equivalence_in_common, equivalence_in_common_2, f2c_gfortran_const, f2c_gfortran_type,
fortran_allocated, fortran_bit_size, fortran_digits, fortran_epsilon, fortran_huge,
fortran_maxexponent, fortran_minexponent, fortran_precision, fortran_radix,
fortran_range, fortran_tiny, func_side_effect_with_common, function_char_result,
function_implicit_interface, function_not_in_interface,
function_not_in_interface_multi_args, function_type_mismatch,
function_type_mismatch_2, global_char_variable_n, global_variable_n, goto_block_if,
impDO_kiss, implicit_character, implicit_character_long, implicit_none_and_common,
implicit_to_explicit_promote, implicit_variable_rn, interface_function_has_save,
interface_in_contains, interface_subroutine, internal_read, intrinsic_in_interface,
intrinsic_switch, kind_not_integer, known_intrinsic_no_decl,
line_continuation_raplace, maxloc, minloc, multi_byte_char, open_read_only,
parameter_3, passing_array_to_function, passing_function, passing_subroutine,
pause_demo, pointer_f90, print, private_public, product, pure_function_arguments,
read_fmt_real, read_fmt_slash, read_fmt_string, read_fmt_x, read_format, read_lines,
read_star_integer, save_module, save_variable, select_type, shape, sin, sqrt,
statement_function, strlen, strlen_in_common, strlen_in_common_2, submodule,
sum_array, sync_all, tan, tanh
```

---

# Phase 1: 输出特性（最高优先级）

> 测试通过依赖 Fortran vs C++ stdout 对比，输出特性必须最先确保正确。
### 1.1 PRINT 语句

#### PRINT 基本

- [ ] `test/print.f`


### 1.2 WRITE 语句

#### WRITE ADVANCE=

- [ ] `test/write_advance.f`

#### WRITE ERR=

- [ ] `test/write_err.f`

#### WRITE IOSTAT=

- [ ] `test/write_iostat.f`

#### WRITE 格式化

- [x] `test/write_format_with_colon.f`

#### WRITE 列表定向

- [x] `test/write_star.f`
- [x] `test/write_star_real_star_4.f`
- [ ] `test/write_star_real_star_8.f`

#### WRITE 基本

- [ ] `test/write.f`

#### WRITE 格式化

- [ ] `test/write_double.f` (⏳ GFORTRAN)
- [ ] `test/write_fmt_double.f` (⏳ GFORTRAN)

#### WRITE 混合I/O

- [ ] `test/write_read_unformatted.f`

#### WRITE 边缘场景

- [ ] `test/write_cref.f`
- [ ] `test/write_extra_parentheses.f` (⏳ GFORTRAN)
- [ ] `test/write_name.f`
- [ ] `test/write_pow.f`
- [ ] `test/write_stmt_1.f` (⏳ GFORTRAN)


### 1.3 WRITE 隐含DO

#### WRITE 隐含DO

- [x] `test/write_implied_do_1.f`
- [x] `test/write_implied_do_2.f`
- [x] `test/write_implied_do_3.f`
- [x] `test/write_implied_do_4.f`
- [x] `test/write_implied_do_5.f`
- [ ] `test/write_read_end_err_implied_do.f`


### 1.4 内部WRITE

#### 内部WRITE

- [x] `test/write_internal_file.f`
- [ ] `test/write_internal_file_2.f`
- [ ] `test/write_internal_file_3.f`
- [ ] `test/write_internal_file_4.f`


### 1.5 FORMAT 语句

#### FORMAT P/E缩放

- [ ] `test/format_escape.f`
- [ ] `test/format_pe.f` (⏳ GFORTRAN)

#### FORMAT 基本

- [ ] `test/format.f`
- [ ] `test/formats.f`

#### FORMAT 复用

- [ ] `test/format_used_twice.f`

#### FORMAT 字符串空白

- [ ] `test/format_str_blank_str.f`

#### FORMAT 嵌套

- [ ] `test/format_nested.f`

#### FORMAT 引号

- [ ] `test/format_quote_syndrome.f`

#### FORMAT 标签

- [ ] `test/label_format.f`

#### FORMAT 语句

- [ ] `test/format_stmt_1.f`


---

# Phase 2: 输入特性

### 2.1 READ 语句

#### READ END/ERR/IOSTAT

- [ ] `test/read_end.f`
- [ ] `test/read_end_empty.f`
- [ ] `test/read_end_err.f`
- [ ] `test/read_end_err_star_double.f`
- [ ] `test/read_err.f`
- [ ] `test/read_fmt_past_end_of_line.f`
- [ ] `test/read_iostat_end_err_1.f`
- [ ] `test/read_iostat_end_err_2.f`
- [ ] `test/read_iostat_from_file.f`
- [ ] `test/read_iostat_from_string.f`
- [ ] `test/read_rec_iostat.f`
- [ ] `test/read_test_1_iostat.f`

#### READ 列表定向

- [ ] `test/read_star.f`
- [ ] `test/read_star_empty.f`
- [ ] `test/read_star_integer.f` (⊘ DIFF)
- [ ] `test/read_star_print_star.f`

#### READ 基本

- [ ] `test/read_format.f` (⊘ DIFF)
- [ ] `test/read_i.f` (⏳ GFORTRAN)
- [ ] `test/read_test_1.f`
- [ ] `test/read_test_2.f`
- [ ] `test/read_test_3.f`

#### READ 多行

- [ ] `test/read_lines.f` (⊘ DIFF)

#### READ 字符转换

- [ ] `test/read_char_to_integer.f`

#### READ 格式化

- [ ] `test/read_fmt_double.f` (⏳ GFORTRAN)
- [ ] `test/read_fmt_real.f` (⊘ DIFF)
- [ ] `test/read_fmt_slash.f` (⊘ DIFF)
- [ ] `test/read_fmt_string.f` (⊘ DIFF)
- [ ] `test/read_fmt_x.f` (⊘ DIFF)

#### READ 隐含DO

- [ ] `test/read_implied_do_1.f`

#### READ 非格式化

- [ ] `test/read_unformatted_str_arr.f` (⏳ GFORTRAN)


---

# Phase 3: I/O 文件操作

### 3.1 文件操作

#### BACKSPACE

- [ ] `test/backspace.f`

#### FLUSH

- [ ] `test/flush.f`
- [ ] `test/flush_external.f`
- [ ] `test/flush_intrinsic.f`

#### INQUIRE

- [ ] `test/inquire.f`
- [ ] `test/inquire_extended.f`
- [ ] `test/inquire_opened.f`

#### NAMELIST

- [ ] `test/namelist.f`
- [ ] `test/namelist_f90.f90`

#### OPEN ACCESS/RECL

- [ ] `test/open_recl_direct.f` (⏳ GFORTRAN)

#### OPEN ACTION

- [ ] `test/open_action.f`
- [ ] `test/open_position_action.f`

#### OPEN BLANK

- [ ] `test/open_blank.f`

#### OPEN DELIM

- [ ] `test/open_delim.f`

#### OPEN PAD

- [ ] `test/open_pad_iostat.f` (⏳ GFORTRAN)

#### OPEN POSITION

- [ ] `test/open_position.f`

#### OPEN REPLACE

- [ ] `test/open_replace.f`

#### OPEN STATUS

- [ ] `test/open_status.f`

#### OPEN 基本

- [ ] `test/openFile.f`

#### OPEN 读写

- [x] `test/open_write_read.f`
- [x] `test/open_write_read_2.f`

#### OPEN 链式

- [ ] `test/open_chain.f`

#### REWIND

- [ ] `test/rewind.f`

#### STREAM I/O

- [ ] `test/stream_io.f90`

#### 直接访问I/O

- [ ] `test/direct_io1.f`
- [ ] `test/direct_io2.f`

#### 非推进I/O

- [ ] `test/non_advancing_io.f90`

#### 非格式化I/O

- [ ] `test/unformatted_experiments.f`


---

# Phase 4: 程序单元

### 4.1 PROGRAM

#### PROGRAM 边缘

- [ ] `test/comment_out_of_function.f`

#### 隐含PROGRAM

- [ ] `test/implied_program.f`
- [ ] `test/implied_trailing_program.f`


### 4.2 SUBROUTINE

#### CALL SUBROUTINE

- [ ] `test/call_subroutine_stmt_2.f`
- [ ] `test/call_subroutine_stmt_3.f`
- [ ] `test/call_subroutine_stmt_4.f`

#### SUBROUTINE

- [ ] `test/subroutine_1.f`
- [ ] `test/subroutine_2.f`
- [ ] `test/subroutine_3.f`
- [ ] `test/subroutine_4.f`
- [ ] `test/subroutine_5.f`
- [ ] `test/subroutine_6.f`
- [ ] `test/subroutine_7.f`
- [ ] `test/subroutine_8.f`
- [ ] `test/subroutine_9.f`
- [ ] `test/subroutine_write_iunit.f`
- [ ] `test/subroutine_zero.f`

#### SUBROUTINE *

- [ ] `test/sub_star.f`

#### SUBROUTINE 数组参数

- [ ] `test/sub_nums_size_capacity.f`

#### SUBROUTINE+FUNCTION

- [ ] `test/sub_fun_1.f`
- [ ] `test/sub_fun_3.f`


### 4.3 FUNCTION

#### FUNCTION 含I/O

- [ ] `test/function_write.f`

#### FUNCTION 复数返回

- [ ] `test/complex_func.f`

#### FUNCTION 多返回

- [ ] `test/function_two_returns_1.f`
- [ ] `test/function_two_returns_2.f`

#### FUNCTION 字符参数

- [ ] `test/char2function.f` (⏳ GFORTRAN)

#### FUNCTION 字符返回

- [ ] `test/character_func.f` (⏳ GFORTRAN)
- [ ] `test/character_function.f`
- [ ] `test/character_function_2.f`
- [ ] `test/character_function_3.f` (⏳ GFORTRAN)

#### FUNCTION 无参

- [ ] `test/function_no_arg.f` (⏳ GFORTRAN)
- [ ] `test/function_no_arg_with_common_in_expression.f`

#### FUNCTION 条件中

- [ ] `test/func_in_if_cond.f`

#### FUNCTION 类型声明

- [ ] `test/function_data_type_in_body.f`

#### FUNCTION 自调用

- [ ] `test/function_calls_with_its_name_as_arg.f`

#### FUNCTION 返回字符

- [ ] `test/return_char.f`


### 4.4 BLOCK DATA

#### BLOCK DATA

- [ ] `test/blockdata_named.f`
- [ ] `test/blockdata_unnamed.f`


### 4.5 ENTRY

#### ENTRY

- [ ] `test/entry_and_format_label.f`
- [ ] `test/entry_and_stmt.f`
- [ ] `test/entry_data_hollerith_bug.f`
- [ ] `test/entry_fun_1.f` (⏳ GFORTRAN)
- [ ] `test/entry_fun_2.f`
- [ ] `test/entry_fun_3.f`
- [ ] `test/entry_have_goto.f`
- [ ] `test/entry_sub_1.f`
- [ ] `test/entry_sub_2.f`
- [ ] `test/entry_sub_3.f`


### 4.6 EXTERNAL

#### EXTERNAL 实参

- [ ] `test/external_arg_function.f`
- [ ] `test/external_arg_layers.f`
- [ ] `test/external_arg_non_const.f`
- [ ] `test/external_arg_pass_call.f`
- [ ] `test/external_arg_simple.f`
- [ ] `test/external_arg_subroutine.f`

#### 隐含EXTERNAL

- [ ] `test/implied_external_arg_sub.f`
- [ ] `test/implied_external_arg_sub_2.f`


### 4.7 INTRINSIC

#### INTRINSIC

- [ ] `test/using_intrinsics.f`

#### 内建 AINT/ANINT

- [ ] `test/intrinsics_anint.f`

#### 内建 IARGC

- [ ] `test/intrinsics_iargc_getarg.f` (⏳ GFORTRAN)

#### 内建 LOG10

- [ ] `test/intrinsics_dlog10.f`

#### 内建 扩展

- [ ] `test/intrinsics_extra.f` (⏳ GFORTRAN)

#### 内建 遗留

- [ ] `test/intrinsics_legacy.f` (⏳ GFORTRAN)

#### 内建作实参

- [ ] `test/intrinsics_as_actual_arg.f`

#### 内建函数调用

- [ ] `test/intrinsic_func_iand.f`
- [ ] `test/intrinsic_func_ishft.f`
- [ ] `test/intrinsic_func_ishft_2.f`
- [ ] `test/intrinsic_with_data_type.f`


---

# Phase 5: 数据类型与声明

### 5.1 INTEGER

#### INTEGER 基本

- [ ] `test/integer.f`

#### INTEGER 字符串

- [ ] `test/integer_str.f`

#### INTEGER*2

- [ ] `test/integer_star_2_array.f`

#### INTEGER*8

- [ ] `test/addIntSize.f` (⏳ GFORTRAN)

#### INTEGER↔CHARACTER

- [ ] `test/integer_character.f`
- [ ] `test/integer_eq_character.f` (⏳ GFORTRAN)


### 5.2 REAL

#### REAL

- [ ] `test/real_array_example.f`
- [ ] `test/real_array_sum.f`
- [ ] `test/real_hollerith.f` (⏳ GFORTRAN)


### 5.3 DOUBLE PRECISION

#### DFLOAT

- [ ] `test/dfloat.f`

#### DOUBLE PRECISION

- [ ] `test/double_literal.f`
- [ ] `test/dp_example.f`


### 5.4 COMPLEX

#### COMPLEX

- [ ] `test/complex1.f`
- [ ] `test/complex2.f`
- [ ] `test/complex3.f`

#### COMPLEX bug

- [ ] `test/complex_bug.f`

#### COMPLEX 参数

- [ ] `test/complex_arg_demo.f`

#### COMPLEX 基本

- [ ] `test/complex.f`
- [ ] `test/complex_basic.f90`

#### COMPLEX 比较

- [ ] `test/complex_compare_integer.f`

#### COMPLEX 示例

- [ ] `test/complex_example.f`

#### COMPLEX 表达式

- [ ] `test/compex2realdouble.f`
- [ ] `test/compexOP.f`
- [ ] `test/compexREAL.f`

#### COMPLEX 调用

- [ ] `test/complex_called.f`

#### COMPLEX→标量

- [ ] `test/complex_to_scalar.f`


### 5.5 LOGICAL

#### LOGICAL EQV/NEQV

- [ ] `test/logical_eqv_neqv.f90`

#### LOGICAL 优先级

- [ ] `test/neqv_priority.f`

#### LOGICAL 基本

- [ ] `test/logical_ops.f`

#### LOGICAL 运算

- [ ] `test/logical_a_or_b.f`

#### LOGICAL*4

- [ ] `test/logical_star_4.f`


### 5.6 CHARACTER

#### CHARACTER 基本

- [ ] `test/character_1_f90.f`

#### CHARACTER 常量

- [ ] `test/const_char2char.f` (⏳ GFORTRAN)

#### CHARACTER 数组

- [ ] `test/character_1_array_passing.f`
- [ ] `test/character_array_in_common.f`

#### CHARACTER 比较

- [ ] `test/char_EQ_long.f` (⏳ GFORTRAN)

#### CHARACTER 赋值

- [ ] `test/character_assign.f`
- [ ] `test/character_assign_star1.f` (⏳ GFORTRAN)
- [ ] `test/character_assign_star1_f90.f` (⏳ GFORTRAN)
- [x] `test/character_assign_star2.f`

#### CHARACTER↔INTEGER

- [ ] `test/character_integer.f` (⏳ GFORTRAN)

#### 字符串+COMMON

- [ ] `test/string_common_dims.f`

#### 字符串数组

- [ ] `test/string_array.f`
- [ ] `test/string_array_declarations.f` (⏳ GFORTRAN)
- [ ] `test/string_sub_array_passing.f` (⏳ GFORTRAN)

#### 字符串赋值

- [ ] `test/string_assign_to_slice.f`


### 5.7 IMPLICIT

#### IMPLICIT

- [ ] `test/implicit_integer_a.f`
- [ ] `test/implicit_ranges.f`


### 5.8 PARAMETER

#### PARAMETER

- [ ] `test/parameter.f`
- [ ] `test/parameter_0x.f`
- [ ] `test/parameter_for_arg_and_cmn_dim.f`
- [ ] `test/parameter_has_function.f`
- [ ] `test/parameter_n.f`
- [ ] `test/parameter_save.f`
- [ ] `test/parameter_save_common.f`
- [ ] `test/parameters_2.f`
- [ ] `test/parameters_recursive.f`
- [ ] `test/parameters_recursive_2.f`


### 5.9 DIMENSION

#### DIMENSION

- [ ] `test/dimensions.f`


### 5.10 类型声明

#### 类型声明

- [ ] `test/data_type_star.f`
- [ ] `test/data_types.f` (⏳ GFORTRAN)

#### 类型声明 DOC

- [ ] `test/doc_data_type_star.f`


### 5.11 KIND

#### KIND参数

- [ ] `test/kind_parameter.f90`

#### TYPE 关键词

- [ ] `test/type.f`


---

# Phase 6: 存储与内存

### 6.1 COMMON

#### COMMON 变体

- [ ] `test/common_variants.f`

#### COMMON 命名冲突

- [ ] `test/common_name_clash.f`
- [ ] `test/common_name_clash_2.f`
- [ ] `test/common_name_clash_3.f`

#### COMMON 基本

- [x] `test/common_0.f`
- [x] `test/common_1.f`
- [x] `test/common_2.f`
- [x] `test/common_3.f`
- [x] `test/common_4.f`
- [x] `test/common_5.f`
- [ ] `test/commons_in_single_line.f`
- [ ] `test/commonymous.f`

#### COMMON 多文件

- [ ] `test/common_multifile_a.f`
- [ ] `test/common_multifile_b.f` (⏳ GFORTRAN)
- [ ] `test/common_multifile_layouts.f`

#### COMMON 符号名

- [ ] `test/common_symbol_names.f`

#### COMMON 间接

- [ ] `test/main_cmn_indirect.f`

#### COMMON+BLOCKDATA

- [ ] `test/common_blockdata_multifile.f`

#### COMMON+EQUIVALENCE

- [ ] `test/common_equivalence_1.f`
- [ ] `test/common_equivalence_2.f`
- [ ] `test/common_equivalence_3.f`
- [ ] `test/common_equivalence_4.f`
- [ ] `test/common_equivalence_5.f`
- [ ] `test/common_equivalence_simple_1.f`
- [ ] `test/common_equivalence_simple_2.f`
- [ ] `test/common_equivalence_simple_3.f`
- [ ] `test/common_equivalence_simple_4.f`
- [ ] `test/common_equivalence_simple_5.f`
- [ ] `test/common_equivalence_simple_6.f`

#### COMMON+POINTER

- [ ] `test/common_pointer.f` (⏳ GFORTRAN)

#### COMMON+SAVE

- [ ] `test/common_save_members.f`

#### COMMON=EQUIVALENCE名

- [ ] `test/comm_EQ_name.f` (⏳ GFORTRAN)


### 6.2 EQUIVALENCE

#### EQUIVALENCE 基本

- [ ] `test/equivalence.f`
- [ ] `test/equivalence_01.f`
- [ ] `test/equivalence_02.f`
- [ ] `test/equivalence_03.f`
- [ ] `test/equivalence_04.f`
- [ ] `test/equivalence_05.f`
- [ ] `test/equivalence_06.f` (⏳ GFORTRAN)
- [ ] `test/equivalence_07.f`
- [ ] `test/equivalence_08.f`
- [ ] `test/equivalence_09.f`
- [ ] `test/equivalence_10.f`
- [ ] `test/equivalence_11.f`
- [ ] `test/equivalence_12.f`
- [ ] `test/equivalence_13.f` (⏳ GFORTRAN)
- [ ] `test/equivalence_14.f` (⏳ GFORTRAN)

#### EQUIVALENCE 混合类型

- [ ] `test/equivalence_mixed.f`

#### EQUIVALENCE 重复

- [ ] `test/equivalence_repeated.f`

#### EQUIVALENCE+COMMON

- [ ] `test/equivalence_with_common.f`

#### EQUIVALENCE+DATA

- [ ] `test/equivalence_data.f`


### 6.3 SAVE

#### SAVE

- [ ] `test/save_0.f`
- [ ] `test/save_1.f`
- [ ] `test/save_2.f`
- [ ] `test/save_3.f`

#### SAVE+EQUIVALENCE

- [ ] `test/save_equivalence_1.f`


### 6.4 DATA

#### DATA BYTE

- [ ] `test/data_byte.f`

#### DATA 双精度

- [ ] `test/data_double_from_double_and_float.f`

#### DATA 基本

- [x] `test/data_01.f`
- [x] `test/data_02.f`
- [x] `test/data_03.f`
- [x] `test/data_04.f`
- [x] `test/data_05.f`
- [x] `test/data_06.f`
- [x] `test/data_07.f`
- [ ] `test/data_08.f` (⏳ GFORTRAN)
- [ ] `test/data_09.f` (⏳ GFORTRAN)
- [ ] `test/data_10.f` (⏳ GFORTRAN)
- [x] `test/data_11.f`
- [ ] `test/data_12.f`
- [ ] `test/data_13.f`
- [x] `test/data_14.f`
- [ ] `test/data_15.f`
- [ ] `test/data_16.f`
- [ ] `test/data_17.f`
- [ ] `test/data_18.f` (⏳ GFORTRAN)
- [ ] `test/data_19.f`
- [ ] `test/data_20.f`
- [ ] `test/data_21.f`
- [ ] `test/data_22.f`
- [ ] `test/data_23.f`
- [ ] `test/data_24.f`
- [ ] `test/data_25.f`
- [ ] `test/data_26.f`
- [ ] `test/data_27.f` (⏳ GFORTRAN)
- [ ] `test/data_28.f`
- [ ] `test/data_29.f`
- [ ] `test/data_30.f`
- [ ] `test/data_31.f`
- [ ] `test/data_32.f`

#### DATA 字符串

- [ ] `test/data_string.f90`

#### DATA 字符串数组

- [ ] `test/data_str_arr.f` (⏳ GFORTRAN)

#### DATA 类型转换

- [ ] `test/data_trans.f`

#### DATA 隐含DO

- [ ] `test/data_implied_do.f` (⏳ GFORTRAN)

#### 声明+DATA

- [ ] `test/decl_and_data.f`


---

# Phase 7: 控制流

### 7.1 GOTO / ASSIGN

#### ASSIGN语句

- [ ] `test/assign_goto.f`
- [ ] `test/assign_stmt_1.f`
- [ ] `test/assign_stmt_2.f`

#### GOTO 回跳

- [ ] `test/goto_back.f`

#### GOTO 复杂

- [ ] `test/goto_spaghetti.f`

#### GOTO 形式

- [ ] `test/goto_forms.f`

#### GOTO 标签位置

- [ ] `test/goto_target_before_else.f`

#### GOTO 跳出DO

- [ ] `test/goto_last_do.f`

#### 计算GOTO

- [x] `test/goto_computed.f`

#### 语句+GOTO

- [ ] `test/stmt_with_goto.f`

#### 赋值GOTO

- [ ] `test/goto_assigned_1.f`
- [ ] `test/goto_assigned_2.f`


### 7.2 IF

#### IF 单行

- [ ] `test/if_write.f`

#### IF 命名

- [ ] `test/if_name_test.f`

#### IF 复杂

- [ ] `test/if_spaghetti.f`

#### IF-ELSE

- [ ] `test/if_else_endif.f`

#### IF-ELSEIF

- [ ] `test/if_elseif_else_endif.f`

#### IF-ENDIF

- [ ] `test/if_endif.f`

#### 算术IF

- [ ] `test/if_arithmetic.f`
- [ ] `test/if_cond_if_arithmetic.f`


### 7.3 DO 循环

#### CYCLE/EXIT

- [x] `test/cycle_exit.f`

#### DO STEP

- [ ] `test/dostep.f`

#### DO WHILE

- [ ] `test/do_while.f`

#### DO 变量传递

- [ ] `test/do_variable_passed.f`

#### DO 嵌套

- [ ] `test/loop_do1.f`
- [ ] `test/loop_do2.f`

#### DO 无限

- [ ] `test/do_infinite.f`

#### DO 标签

- [ ] `test/do_label.f`

#### DO 空体

- [x] `test/do_empty.f90`

#### DO 索引

- [ ] `test/do_ix_num.f`

#### DO-ENDDO

- [ ] `test/do_enddo.f`

#### EXIT/CYCLE 命名

- [ ] `test/exit_cycle_named.f90`


### 7.4 STOP / PAUSE

#### PAUSE

- [ ] `test/pause.f`
- [ ] `test/pause_demo.f`

#### STOP

- [ ] `test/stop_bare.f`
- [ ] `test/stop_integer.f`
- [ ] `test/stop_string.f`


### 7.5 SELECT CASE

#### CASE 变量名

- [ ] `test/case_as_var.f`

#### SELECT CASE

- [ ] `test/select_case.f90`
- [ ] `test/select_case1.f`
- [ ] `test/select_case2.f`
- [ ] `test/select_case_example.f`

#### SELECT 嵌套

- [ ] `test/nested_select_if_demo.f`


### 7.6 交替返回

#### 交替返回

- [ ] `test/alter_return_in_entry.f`
- [ ] `test/alternate_return_3labels.f`
- [ ] `test/alternate_return_mixed.f`
- [ ] `test/alternate_return_save.f`


### 7.7 作用域

#### 作用域

- [ ] `test/scopes_1.f`
- [ ] `test/scopes_2.f`
- [ ] `test/scopes_3.f`
- [ ] `test/scopes_4.f`


### 7.8 递归

#### 递归子程序

- [ ] `test/recursive_subroutine.f`
- [ ] `test/recursive_subroutine_f90.f90` (⏳ GFORTRAN)


---

# Phase 8: 数组操作

### 8.1 F77 数组

#### 3D数组

- [ ] `test/triple_3d.f`
- [ ] `test/triple_3d_common.f`

#### DOT_PRODUCT

- [ ] `test/dot_product.f`

#### MATMUL

- [ ] `test/matmul.f`
- [ ] `test/matmul_complex.f`
- [ ] `test/matmul_real.f`

#### MAXVAL

- [ ] `test/maxval.f`

#### TRANSPOSE

- [ ] `test/transpose.f`

#### 切片

- [ ] `test/slice1.f`
- [ ] `test/slice2.f`

#### 切片 开放范围

- [ ] `test/slice_open_range.f`

#### 数组 假定大小

- [ ] `test/array_origin.f`

#### 数组 浮点

- [ ] `test/arr_float_2.f`

#### 数组+COMMON

- [ ] `test/array_in_common_startwith_0.f`

#### 数组+内建

- [ ] `test/array_in_abs.f`

#### 数组传参

- [ ] `test/passing_arrays.f`
- [ ] `test/passing_arrays_2.f`

#### 数组元素赋值

- [ ] `test/assign_to_array_elements.f`

#### 数组切片传参

- [ ] `test/pass_array_slice.f`

#### 数组声明

- [ ] `test/array_declaration_1.f`
- [ ] `test/array_declaration_2.f`
- [ ] `test/array_declaration_3.f`

#### 数组示例

- [ ] `test/array_example.f`

#### 数组赋值

- [ ] `test/array_assign.f`

#### 数组运算

- [ ] `test/array_operations.f`


### 8.2 F90 数组增强

#### ALLOCATABLE

- [ ] `test/allocatable.f`

#### F90数组声明

- [ ] `test/f90_array.f`

#### FORALL

- [ ] `test/forall_construct.f90` (⏳ GFORTRAN)

#### RESHAPE

- [ ] `test/reshape.f90` (⏳ GFORTRAN)

#### WHERE

- [ ] `test/where_construct.f90`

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

- [ ] `test/automatic_array.f90`


---

# Phase 9: 表达式与运算符

### 9.1 算术表达式

#### 2整型

- [ ] `test/2int.f`

#### 加法 实型

- [ ] `test/add_reals.f`

#### 双精度+整型

- [ ] `test/add_dp_integer.f`

#### 字符串加数

- [ ] `test/str_addends_begin.f`

#### 字符串拼接

- [ ] `test/add_strings.f`

#### 字符串拼接 //

- [ ] `test/string_concat.f`

#### 字符串比较

- [ ] `test/string_compare.f`

#### 字符串续行

- [ ] `test/string_spanning_continuation_lines.f`

#### 常量表达式

- [ ] `test/const_expressions.f`
- [ ] `test/const_expressions_2.f`

#### 整型字面量比较

- [ ] `test/int_literal_eq_int_literal.f`

#### 混合类型+

- [ ] `test/add_real_integer.f`

#### 运算符综合

- [ ] `test/ops.f`


### 9.2 逻辑运算

#### 逻辑运算 .AND./.OR./.NOT.

- [x] `test/and.f`
- [x] `test/not.f`
- [x] `test/or.f`
- [x] `test/xor.f`


### 9.3 关系运算

#### 关系运算

- [ ] `test/equal_operands.f`


### 9.4 幂运算

#### 幂运算 **

- [ ] `test/power.f`
- [ ] `test/power_2.f`


---

# Phase 10: 内建函数

### 10.1 数学内建

#### ABS/SIGN/DIM/EXP

- [ ] `test/cabs.f` (⏳ GFORTRAN)
- [ ] `test/dim.f`
- [ ] `test/exp.f`
- [ ] `test/sign.f`

#### DIM+PARAMETER

- [ ] `test/dim_with_parameter.f`

#### IDIM/DDIM

- [ ] `test/ddim.f` (⏳ GFORTRAN)
- [ ] `test/idim.f`

#### MAX/MIN 系列

- [ ] `test/dmax1.f`
- [ ] `test/max0.f`
- [ ] `test/max_op.f`
- [ ] `test/min0.f`
- [ ] `test/std_max.f`

#### MOD

- [ ] `test/mod_integers.f`


### 10.2 三角函数

#### 三角函数

- [ ] `test/atan2.f` (⏳ GFORTRAN)
- [ ] `test/atand.f`
- [ ] `test/cosd.f`
- [ ] `test/sind.f`

#### 双曲函数

- [ ] `test/cosh.f`

#### 双精度三角函数

- [ ] `test/dcos.f`
- [ ] `test/dsin_example.f`
- [ ] `test/dtanh.f`

#### 复数数学函数

- [ ] `test/ccos.f`
- [ ] `test/cexp.f`
- [ ] `test/clog.f`
- [ ] `test/csqrt.f`


### 10.3 字符串内建

#### 字符串内建

- [ ] `test/adjustl.f`
- [ ] `test/adjustr.f`
- [ ] `test/len_trim.f`
- [ ] `test/trim.f`


### 10.4 位操作内建

#### IEOR/字符串操作

- [ ] `test/fem_ieor.f`
- [ ] `test/fem_str_operator.f`

#### 位操作内建

- [x] `test/btest.f`
- [ ] `test/iand.f`
- [ ] `test/ibclr.f`
- [ ] `test/ibset.f`
- [ ] `test/ieor.f`
- [ ] `test/ior.f`


### 10.5 类型转换内建

#### 类型转换内建

- [ ] `test/comp_to_real.f`
- [ ] `test/conjg.f`
- [ ] `test/dcmplx.f` (⏳ GFORTRAN)
- [ ] `test/dimag.f` (⏳ GFORTRAN)
- [ ] `test/dint.f` (⏳ GFORTRAN)
- [ ] `test/dreal.f` (⏳ GFORTRAN)
- [ ] `test/ifix.f`
- [ ] `test/imag.f`
- [ ] `test/toreal.f`


### 10.6 杂项内建

#### TRANSFER

- [ ] `test/transfer1.f`
- [ ] `test/transfer2.f`
- [ ] `test/transfer3.f`
- [ ] `test/transfer_with_literal.f`

#### 杂项内建

- [ ] `test/ceiling.f`
- [ ] `test/erf.f`
- [ ] `test/errno.f`
- [ ] `test/floor.f`
- [ ] `test/huge.f`

#### 特殊内建

- [ ] `test/msig.f`
- [ ] `test/sbut11.f` (⏳ GFORTRAN)
- [ ] `test/sf.f`

#### 系统内建

- [ ] `test/loc.f`
- [ ] `test/random_number.f`
- [ ] `test/sizeof.f`
- [ ] `test/time.f`
- [ ] `test/wall_time.f` (⏳ GFORTRAN)


---

# Phase 11: 特殊语法与非标准扩展

### 11.1 Cray Pointer

#### Cray Pointer

- [ ] `test/cray_f90_pointer_mix.f90`
- [ ] `test/cray_pointer1.f`
- [ ] `test/cray_pointer2.f`
- [ ] `test/cray_pointer3.f`
- [ ] `test/cray_pointer4.f`
- [ ] `test/cray_pointer5.f`
- [ ] `test/cray_pointer6.f`
- [ ] `test/cray_pointer_basic.f`
- [ ] `test/cray_pointer_common.f`
- [ ] `test/cray_pointer_common_equivalence.f`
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

- [ ] `test/f90_pointer_allocate.f`
- [ ] `test/f90_pointer_associate.f`
- [ ] `test/f90_pointer_deallocate.f`
- [ ] `test/f90_pointer_nullify.f`
- [ ] `test/f90_pointer_slice.f`

#### F90 POINTER/TARGET

- [ ] `test/pointer_target.f90`


### 11.3 Hollerith / 十六进制 / BOZ

#### BOZ

- [ ] `test/boz.f` (⏳ GFORTRAN)

#### Hollerith

- [ ] `test/hollerith.f` (⏳ GFORTRAN)
- [ ] `test/hollerith_data.f`
- [ ] `test/hollerith_data2.f`
- [ ] `test/hollerith_disruptor.f`
- [ ] `test/hollerith_literal.f` (⏳ GFORTRAN)
- [ ] `test/hollerith_repeat.f`
- [ ] `test/hollerith_space.f`

#### 十六进制

- [ ] `test/hexadecimal.f` (⏳ GFORTRAN)


### 11.4 实参/形参不匹配

#### 参数不匹配 其他

- [ ] `test/mismatch_args.f`

#### 参数数量不匹配

- [ ] `test/param_mismatch.f` (⏳ GFORTRAN)

#### 实参/形参不匹配

- [ ] `test/arg_mismatch_external.f` (⏳ GFORTRAN)
- [ ] `test/arg_mismatch_extra.f`
- [ ] `test/arg_mismatch_fewer.f`
- [ ] `test/arg_mismatch_kind.f`
- [ ] `test/arg_mismatch_scalar_array.f`
- [ ] `test/arg_mismatch_string.f`
- [ ] `test/arg_mismatch_type.f`

#### 缺少参数

- [ ] `test/lack_para.f`


### 11.5 动态参数

#### 动态参数

- [ ] `test/dynamic_parameters_1.f`
- [ ] `test/dynamic_parameters_2.f`
- [ ] `test/dynamic_parameters_3.f`
- [ ] `test/dynamic_parameters_4.f`
- [ ] `test/dynamic_parameters_5.f`


---

# Phase 12: F90 模块系统

### 12.1 MODULE / USE

#### F90 多模块

- [ ] `test/f90_module1.f90`
- [ ] `test/f90_module2.f90`
- [ ] `test/f90_module3.f90`
- [ ] `test/f90_module_for_each_entry.f90`

#### MODULE PRIVATE/PUBLIC

- [ ] `test/module_access.f90`

#### MODULE 基本

- [ ] `test/module_simple.f90`

#### MODULE+CONTAINS

- [ ] `test/module_contains.f90`

#### USE

- [ ] `test/use_module.f`

#### USE ONLY

- [ ] `test/module_use_only.f90`

#### USE 重命名

- [ ] `test/module_use_rename.f90`


### 12.2 派生类型

#### F90 STRUCT

- [ ] `test/f90_struct.f`

#### SEQUENCE TYPE

- [ ] `test/sequence_type.f90`

#### STRUCTURE/RECORD

- [ ] `test/structure_record.f90` (⏳ GFORTRAN)

#### 派生类型 基本

- [ ] `test/derived_type.f90` (⏳ GFORTRAN)

#### 派生类型 嵌套

- [ ] `test/derived_type_nested.f90`

#### 派生类型 默认初始化

- [ ] `test/derived_type_default_init.f90`


### 12.3 F90 声明增强

#### F90 CHARACTER

- [ ] `test/f90_character_dim_and_size.f90`

#### F90 初始化数据对象

- [ ] `test/f90_initialized_data_objects.f90`

#### F90 声明初始化

- [ ] `test/f90_assign_at_declare.f`

#### F90 多属性声明

- [ ] `test/f90_multi_attribute.f90`
- [ ] `test/f90_multi_attribute2.f90`

#### F90 字符声明初始化

- [ ] `test/f90_assign_char_at_decl.f90`

#### F90 数组声明初始化

- [ ] `test/f90_assign_array_at_decl.f90`
- [ ] `test/f90_assign_character_array_at_decl.f90`

#### VOLATILE

- [ ] `test/volatile.f90`


### 12.4 F90 自由格式

#### F90 .NE. token

- [ ] `test/f90_ne_token.f`

#### F90 分号

- [ ] `test/f90_semicolon.f90`
- [ ] `test/semicolon.f90`

#### F90 分隔行

- [ ] `test/f90_seperate_line.f90`

#### F90 多行字符串

- [ ] `test/f90_multi_line_string.f90`

#### F90 多行续行

- [ ] `test/f90_multi_lines_sub_name.f90`

#### F90 注释

- [ ] `test/f90_line_breaker_and_comment.f90`

#### F90 自由格式

- [ ] `test/f90_no_head_space.f90`


### 12.5 F90 I/O 增强

#### F90 OPEN

- [ ] `test/f90_open_pad.f90`


### 12.6 F90 过程增强

#### CONTAINS

- [ ] `test/contains_conflict_name.f`
- [ ] `test/contains_func_in_func.f` (⏳ GFORTRAN)
- [ ] `test/contains_func_in_if.f`
- [ ] `test/contains_func_in_sub.f`
- [ ] `test/contains_func_in_sub2.f`
- [ ] `test/contains_sub_in_func.f` (⏳ GFORTRAN)
- [ ] `test/contains_sub_in_if.f`
- [ ] `test/contains_sub_in_if2.f`
- [ ] `test/contains_sub_in_if_loc.f`
- [ ] `test/contains_sub_in_sub.f`
- [ ] `test/contains_sub_in_sub2.f`

#### ELEMENTAL

- [ ] `test/elemental_function.f90`

#### F90 函数含CONTAINS

- [ ] `test/f90_func_contains_func.f90`

#### GENERIC

- [ ] `test/generic_interface.f90`

#### INTENT

- [ ] `test/intent_attribute.f90` (⏳ GFORTRAN)

#### INTERFACE

- [ ] `test/interface.f`

#### INTERFACE块

- [ ] `test/interface_block.f90`

#### OPERATOR重载

- [ ] `test/operator_overload.f90`

#### OPTIONAL

- [ ] `test/optional_arg.f90`

#### PURE

- [ ] `test/pure_function.f90`

#### 内部过程

- [ ] `test/internal_procedure.f90`

#### 重载

- [ ] `test/overload.f`


---

# Phase 13: 杂项

### 13.1 杂项测试

#### CALL AMIN1

- [ ] `test/call_amin1_para.f`

#### CALL Fortran或

- [ ] `test/call_fortran_or_para.f`

#### CALL MATMUL

- [ ] `test/call_matmul_para.f`

#### CALL MOD

- [x] `test/call_mod.f`

#### CALL 函数指针

- [ ] `test/call_func_var_pointer.f` (⏳ GFORTRAN)

#### CALL 循环

- [ ] `test/call_wloop_para.f`

#### CALL 无返回值函数

- [ ] `test/call_no_var_func.f` (⏳ GFORTRAN)

#### CALL 网格

- [ ] `test/call_grids3_para.f`

#### INCLUDE

- [ ] `test/include.f` (⏳ GFORTRAN)

#### INCLUDE 测试

- [ ] `test/include_test.f`

#### Tab综合征

- [ ] `test/tab_syndrome.f`

#### 传参 字符

- [ ] `test/pass_character.f`

#### 传参 整型→字符

- [ ] `test/pass_int_for_char.f`

#### 依赖环

- [ ] `test/dependency_cycle.f`

#### 分号

- [ ] `test/semicolon_example.f`

#### 分隔行

- [ ] `test/seperate_line.f`

#### 初始化示例

- [ ] `test/init_example.f`

#### 合并声明

- [ ] `test/combine_decl_1.f`

#### 向量差

- [ ] `test/vector_difference.f`

#### 声明位置

- [ ] `test/decl_before_if.f`

#### 常量分析

- [ ] `test/const_analysis_1.f`
- [ ] `test/const_analysis_2.f`

#### 整型初始化

- [ ] `test/int_initialized_of_long.f`

#### 文件输入

- [ ] `test/getfilein.f`

#### 未用参数

- [ ] `test/unused_arg_implicit_none.f`
- [ ] `test/unused_args.f`

#### 标识符

- [ ] `test/identifier_lack.f`
- [ ] `test/identifier_prefix.f`

#### 注释

- [ ] `test/comments.f`

#### 混淆变量名

- [ ] `test/confusing_var_names.f`

#### 语句函数

- [ ] `test/statement_function.f` (⏳ GFORTRAN)

#### 转换配方

- [ ] `test/conv_recipe.f`

#### 长行

- [ ] `test/long_lines.f`


### 13.2 未分类

#### 未分类

- [ ] `test/RealFem.f`
- [ ] `test/SizeAndSize.f`
- [ ] `test/dmaxANDdmint.f`
- [ ] `test/double2compexdouble.f`
- [ ] `test/fem_str_operator1.f`
- [ ] `test/invalidOctalDigit.f`
- [ ] `test/param_with_bracket.f`
- [ ] `test/passing_const_var.f`
- [ ] `test/passing_strings.f`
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
