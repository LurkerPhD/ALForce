# DeepF2C 测试驱动开发计划
> **基线**: 所有测试（双编译器 gfortran / ifort）
> **验证方式**: `python run.py` 全 Phase PASS 则勾选
> **自动生成**: `python3 gen_progress.py`

**状态标记**: `[ ]` 未通过 | `[x]` 已 PASS

## 统计

| 状态 | 数量 |
|------|------|
| ❌ C++编译失败 (build) | 0 |
| ❌ convert失败 | 0 |
| ⚠ 输出不一致 (DIFF) | 5 |
| ⊘ 黑名单 (blacklist) | 18 |
| ✅ 已完成 (PASS) | 624 |
| **总计** | **647** |

### ❌ C++编译失败

> C++ 编译失败或有链接错误

_(无)_

### ❌ convert失败

> Pipeline 转换（Fortran → C++）失败

_(无)_

### ⚠ 输出不一致

> C++ 输出与 Fortran 基准对比不一致

[ ] arg_mismatch_external — 案例 2/3 已修复（INTEGER→REAL 匹配，参数不足崩溃），案例 1 因运行时库 ABI 寄存器值差异无法精确匹配
[ ] arg_mismatch_kind — 修复了 F/I 格式溢出检测，Mixed 类型不匹配案例已匹配；I4→I8 案例因读取相邻内存（栈布局差异）无法修复
[x] equivalence_with_common — `_fortran_type_size` 中 ifort `-i8` 模式下 LOGICAL 应提升为 8 字节
[ ] formats — D 格式写出时指数符号固定为 'E' 而非 'D'（运行时 bug，与本次修改无关）
[x] logical_eqv_neqv — 修复 `_parse_io_list` 在 I/O 列表处理中，遇到括号后跟二元运算符（如 .EQV./.NEQV.）时未正确还原为表达式解析
[ ] string_concat
[ ] write_stmt_1

### ⊘ 黑名单

> 编译器限制导致无法编译，不纳入开发

[ ] addIntSize
[ ] calling_conversion_check
[ ] char2function
[ ] pause
[ ] pause_demo
[ ] read_fmt_real
[ ] read_fmt_slash
[ ] read_fmt_string
[ ] read_fmt_x
[ ] read_format
[ ] read_implied_do_1
[ ] read_lines
[ ] read_star
[ ] read_star_empty
[ ] read_star_integer
[ ] read_star_print_star
[ ] sbut11
[ ] wall_time

### ✅ 已完成

> 编译 + 运行 + 输出对比全部通过

[x] 2int
[x] RealFem
[x] SizeAndSize
[x] add_dp_integer
[x] add_real_integer
[x] add_reals
[x] add_strings
[x] adjustl
[x] adjustr
[x] allocatable
[x] allocatable_f90
[x] alter_return_in_entry
[x] alternate_return_3labels
[x] alternate_return_mixed
[x] alternate_return_save
[x] and
[x] arg_mismatch_extra
[x] arg_mismatch_scalar_array
[x] arg_mismatch_string
[x] arg_mismatch_type
[x] arg_mismatch_fewer — 参数不足时复用上一实参地址模拟 ifort ABI 行为
[x] arr_float_2
[x] array_assign
[x] array_constructor
[x] array_declaration_1
[x] array_declaration_2
[x] array_declaration_3
[x] array_example
[x] array_in_abs
[x] array_in_common_startwith_0
[x] array_intrinsics
[x] array_operations
[x] array_ops
[x] array_origin
[x] array_slice
[x] assign_goto
[x] assign_stmt_1
[x] assign_stmt_2
[x] assign_to_array_elements
[x] assumed_shape_array
[x] atan2
[x] atand
[x] automatic_array
[x] backspace
[x] blockdata_named
[x] blockdata_unnamed
[x] boz
[x] btest
[x] cabs
[x] call_amin1_para
[x] call_fortran_or_para
[x] call_func_var_pointer
[x] call_grids3_para
[x] call_matmul_para
[x] call_mod
[x] call_no_var_func
[x] call_subroutine_stmt_2
[x] call_subroutine_stmt_3
[x] call_subroutine_stmt_4
[x] call_wloop_para
[x] case_as_var
[x] ccos
[x] ceiling
[x] cexp
[x] char_EQ_long
[x] character_1_array_passing
[x] character_1_f90
[x] character_array_in_common
[x] character_assign
[x] character_assign_star1
[x] character_assign_star1_f90
[x] character_assign_star2
[x] character_func
[x] character_function
[x] character_function_2
[x] character_function_3
[x] character_integer
[x] clog
[x] combine_decl_1
[x] comm_EQ_name
[x] comment_out_of_function
[x] comments
[x] common_0
[x] common_1
[x] common_2
[x] common_3
[x] common_4
[x] common_5
[x] common_blockdata_multifile
[x] common_equivalence_1
[x] common_equivalence_2
[x] common_equivalence_3
[x] common_equivalence_4
[x] common_equivalence_5
[x] common_equivalence_simple_1
[x] common_equivalence_simple_2
[x] common_equivalence_simple_3
[x] common_equivalence_simple_4
[x] common_equivalence_simple_5
[x] common_equivalence_simple_6
[x] common_multifile_a
[x] common_multifile_b
[x] common_multifile_layouts
[x] common_name_clash
[x] common_name_clash_2
[x] common_name_clash_3
[x] common_pointer
[x] common_save_members
[x] common_symbol_names
[x] common_variants
[x] commons_in_single_line
[x] commonymous
[x] comp_to_real
[x] compex2realdouble
[x] compexOP
[x] compexREAL
[x] complex
[x] complex1
[x] complex2
[x] complex3
[x] complex_arg_demo
[x] complex_basic
[x] complex_bug
[x] complex_called
[x] complex_compare_integer
[x] complex_example
[x] complex_func
[x] complex_to_scalar
[x] confusing_var_names
[x] conjg
[x] const_analysis_1
[x] const_analysis_2
[x] const_char2char
[x] const_expressions
[x] const_expressions_2
[x] contains_conflict_name
[x] contains_func_in_func
[x] contains_func_in_if
[x] contains_func_in_sub
[x] contains_func_in_sub2
[x] contains_sub_in_func
[x] contains_sub_in_if
[x] contains_sub_in_if2
[x] contains_sub_in_if_loc
[x] contains_sub_in_sub
[x] contains_sub_in_sub2
[x] conv_recipe
[x] cosd
[x] cosh
[x] cray_f90_pointer_mix
[x] cray_pointer1
[x] cray_pointer2
[x] cray_pointer3
[x] cray_pointer4
[x] cray_pointer5
[x] cray_pointer6
[x] cray_pointer_basic
[x] cray_pointer_common
[x] cray_pointer_common_equivalence
[x] cray_pointer_equivalence
[x] csqrt
[x] cycle_exit
[x] data_01
[x] data_02
[x] data_03
[x] data_04
[x] data_05
[x] data_06
[x] data_07
[x] data_08
[x] data_09
[x] data_10
[x] data_11
[x] data_12
[x] data_13
[x] data_14
[x] data_15
[x] data_16
[x] data_17
[x] data_18
[x] data_19
[x] data_20
[x] data_21
[x] data_22
[x] data_23
[x] data_24
[x] data_25
[x] data_26
[x] data_27
[x] data_28
[x] data_29
[x] data_30
[x] data_31
[x] data_32
[x] data_byte
[x] data_double_from_double_and_float
[x] data_implied_do
[x] data_str_arr
[x] data_string
[x] data_trans
[x] data_type_star
[x] data_types
[x] dcmplx
[x] dcos
[x] ddim
[x] decl_and_data
[x] decl_before_if
[x] dependency_cycle
[x] derived_type
[x] derived_type_default_init
[x] derived_type_nested
[x] dfloat
[x] dim
[x] dim_with_parameter
[x] dimag
[x] dimensions
[x] dint
[x] direct_io1
[x] direct_io2
[x] dmax1
[x] dmaxANDdmint
[x] do_empty
[x] do_enddo
[x] do_infinite
[x] do_ix_num
[x] do_label
[x] do_variable_passed
[x] do_while
[x] doc_data_type_star
[x] dostep
[x] dot_product
[x] double2compexdouble
[x] double_literal
[x] dp_example
[x] dreal
[x] dsin_example
[x] dtanh
[x] dynamic_parameters_1
[x] dynamic_parameters_2
[x] dynamic_parameters_3
[x] dynamic_parameters_4
[x] dynamic_parameters_5
[x] entry_and_format_label
[x] entry_and_stmt
[x] entry_data_hollerith_bug
[x] entry_fun_1
[x] entry_fun_2
[x] entry_fun_3
[x] entry_have_goto
[x] entry_sub_1
[x] entry_sub_2
[x] entry_sub_3
[x] elemental_function
[x] equal_operands
[x] equivalence
[x] equivalence_01
[x] equivalence_02
[x] equivalence_03
[x] equivalence_04
[x] equivalence_05
[x] equivalence_06
[x] equivalence_07
[x] equivalence_08
[x] equivalence_09
[x] equivalence_10
[x] equivalence_11
[x] equivalence_12
[x] equivalence_13
[x] equivalence_14
[x] equivalence_data
[x] equivalence_mixed
[x] equivalence_repeated
[x] erf
[x] errno
[x] exit_cycle_named
[x] exp
[x] external_arg_function
[x] external_arg_layers
[x] external_arg_non_const
[x] external_arg_pass_call
[x] external_arg_simple
[x] external_arg_subroutine
[x] f90_array
[x] f90_assign_array_at_decl
[x] f90_assign_at_declare
[x] f90_assign_char_at_decl
[x] f90_assign_character_array_at_decl
[x] f90_character_dim_and_size
[x] f90_func_contains_func
[x] f90_initialized_data_objects
[x] f90_line_breaker_and_comment
[x] f90_module1
[x] f90_module2
[x] f90_module3
[x] f90_module_for_each_entry
[x] f90_multi_attribute
[x] f90_multi_attribute2
[x] f90_multi_line_string
[x] f90_multi_lines_sub_name
[x] f90_ne_token
[x] f90_no_head_space
[x] f90_open_pad
[x] f90_pointer_allocate
[x] f90_pointer_associate
[x] f90_pointer_deallocate
[x] f90_pointer_nullify
[x] f90_pointer_slice
[x] f90_semicolon
[x] f90_seperate_line
[x] f90_struct
[x] fem_ieor
[x] fem_str_operator
[x] fem_str_operator1
[x] floor
[x] flush
[x] flush_external
[x] flush_intrinsic
[x] forall_construct
[x] format
[x] format_escape
[x] format_nested
[x] format_pe
[x] format_quote_syndrome
[x] format_stmt_1
[x] format_str_blank_str
[x] format_used_twice
[x] formats
[x] func_in_if_cond
[x] function_calls_with_its_name_as_arg
[x] function_data_type_in_body
[x] function_no_arg
[x] function_no_arg_with_common_in_expression
[x] function_two_returns_1
[x] function_two_returns_2
[x] function_write
[x] generic_interface
[x] getfilein
[x] goto_assigned_1
[x] goto_assigned_2
[x] goto_back
[x] goto_computed
[x] goto_forms
[x] goto_last_do
[x] goto_spaghetti
[x] goto_target_before_else
[x] hexadecimal
[x] hollerith
[x] hollerith_data
[x] hollerith_data2
[x] hollerith_disruptor
[x] hollerith_literal
[x] hollerith_repeat
[x] hollerith_space
[x] huge
[x] iand
[x] ibclr
[x] ibset
[x] identifier_lack
[x] identifier_prefix
[x] idim
[x] ieor
[x] if_arithmetic
[x] if_cond_if_arithmetic
[x] if_else_endif
[x] if_elseif_else_endif
[x] if_endif
[x] if_name_test
[x] if_spaghetti
[x] if_write
[x] ifix
[x] imag
[x] implicit_integer_a
[x] implicit_ranges
[x] implied_external_arg_sub
[x] implied_external_arg_sub_2
[x] implied_program
[x] implied_trailing_program
[x] include
[x] include_test
[x] init_example
[x] inquire
[x] inquire_extended
[x] inquire_opened
[x] int_initialized_of_long
[x] int_literal_eq_int_literal
[x] integer
[x] integer_character
[x] integer_eq_character
[x] integer_star_2_array
[x] integer_str
[x] intent_attribute
[x] interface
[x] interface_block
[x] internal_procedure
[x] intrinsic_func_iand
[x] intrinsic_func_ishft
[x] intrinsic_func_ishft_2
[x] intrinsic_with_data_type
[x] intrinsics_anint
[x] intrinsics_as_actual_arg
[x] intrinsics_dlog10
[x] intrinsics_extra
[x] intrinsics_iargc_getarg
[x] intrinsics_legacy
[x] invalidOctalDigit
[x] ior
[x] kind_parameter
[x] label_format
[x] lack_para
[x] len_trim
[x] loc
[x] logical_a_or_b
[x] logical_ops
[x] logical_star_4
[x] long_lines
[x] loop_do1
[x] loop_do2
[x] main_cmn_indirect
[x] matmul
[x] matmul_complex
[x] matmul_real
[x] max0
[x] max_op
[x] maxval
[x] min0
[x] mismatch_args
[x] mod_integers
[x] module_access
[x] module_contains
[x] module_simple
[x] module_use_only
[x] module_use_rename
[x] msig
[x] multi_common
[x] namelist
[x] namelist_f90
[x] neqv_priority
[x] nested_select_if_demo
[x] non_advancing_io
[x] not
[x] openFile
[x] open_action
[x] open_blank
[x] open_chain
[x] open_delim
[x] open_pad_iostat
[x] open_position
[x] open_position_action
[x] open_recl_direct
[x] open_replace
[x] open_status
[x] open_write_read
[x] open_write_read_2
[x] operator_overload
[x] ops
[x] optional_arg
[x] or
[x] overload
[x] param_mismatch
[x] param_with_bracket
[x] parameter
[x] parameter_0x
[x] parameter_for_arg_and_cmn_dim
[x] parameter_has_function
[x] parameter_n
[x] parameter_save
[x] parameter_save_common
[x] parameters_2
[x] parameters_recursive
[x] parameters_recursive_2
[x] pass_array_slice
[x] pass_character
[x] pass_int_for_char
[x] passing_arrays
[x] passing_arrays_2
[x] passing_const_var
[x] passing_cray
[x] passing_strings
[x] point_chage
[x] pointee_character
[x] pointee_undeclared
[x] pointer_target
[x] pointer_with_double_precision
[x] power
[x] power_2
[x] print
[x] pure_function
[x] random_number
[x] read_char_to_integer
[x] read_end
[x] read_end_empty
[x] read_end_err
[x] read_end_err_star_double
[x] read_err
[x] read_fmt_double
[x] read_fmt_past_end_of_line
[x] read_i
[x] read_iostat_end_err_1
[x] read_iostat_end_err_2
[x] read_iostat_from_file
[x] read_iostat_from_string
[x] read_rec_iostat
[x] read_test_1
[x] read_test_1_iostat
[x] read_test_2
[x] read_test_3
[x] read_unformatted_str_arr
[x] real_array_example
[x] real_array_sum
[x] real_hollerith
[x] recursive_subroutine
[x] recursive_subroutine_f90
[x] reshape
[x] return_char
[x] rewind
[x] save_0
[x] save_1
[x] save_2
[x] save_3
[x] save_equivalence_1
[x] scopes_1
[x] scopes_2
[x] scopes_3
[x] scopes_4
[x] select_case
[x] select_case1
[x] select_case2
[x] select_case_example
[x] semicolon
[x] semicolon_example
[x] seperate_line
[x] sequence_type
[x] sf
[x] sign
[x] sind
[x] sizeRev
[x] sizeof
[x] slice1
[x] slice2
[x] slice_open_range
[x] statement_function
[x] std_max
[x] stmt_with_goto
[x] stop_bare
[x] stop_integer
[x] stop_string
[x] str_addends_begin
[x] stream_io
[x] string_array
[x] string_array_declarations
[x] string_assign_to_slice
[x] string_common_dims
[x] string_compare
[x] string_spanning_continuation_lines
[x] string_sub_array_passing
[x] strings_size_dim
[x] strings_size_dim_data
[x] structure_record
[x] sub_fun_1
[x] sub_fun_3
[x] sub_nums_size_capacity
[x] sub_star
[x] subroutine_1
[x] subroutine_2
[x] subroutine_3
[x] subroutine_4
[x] subroutine_5
[x] subroutine_6
[x] subroutine_7
[x] subroutine_8
[x] subroutine_9
[x] subroutine_write_iunit
[x] subroutine_zero
[x] sum
[x] tab_syndrome
[x] time
[x] toreal
[x] transfer1
[x] transfer2
[x] transfer3
[x] transfer_with_literal
[x] transpose
[x] trim
[x] triple_3d
[x] triple_3d_common
[x] type
[x] unformatted_experiments
[x] unused_arg_implicit_none
[x] unused_args
[x] use_module
[x] using_intrinsics
[x] vector_difference
[x] volatile
[x] where_construct
[x] write
[x] write_1
[x] write_advance
[x] write_cref
[x] write_double
[x] write_err
[x] write_extra_parentheses
[x] write_fmt_double
[x] write_format
[x] write_format_with_colon
[x] write_implied_do_1
[x] write_implied_do_2
[x] write_implied_do_3
[x] write_implied_do_4
[x] write_implied_do_5
[x] write_internal_file
[x] write_internal_file_2
[x] write_internal_file_3
[x] write_internal_file_4
[x] write_iostat
[x] write_name
[x] write_pow
[x] write_read_end_err_implied_do
[x] write_read_unformatted
[x] write_real
[x] write_star
[x] write_star_real_star_4
[x] write_star_real_star_8
[x] xor

