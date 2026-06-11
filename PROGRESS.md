# DeepF2C 测试驱动开发计划

> **基线**: 所有非黑名单测试。**黑名单**（`gfortran`/`convert`/`build`/`diff`）不纳入开发。
> **验证方式**: `python run.py` 全Phase PASS则勾选。**输出特性优先级最高**（PASS依赖输出对比）。

**状态标记**: `[ ]` 未通过 | `[x]` 已PASS

## 统计

| 状态 | 数量 |
|------|------|
| ❌ C++编译失败 (build) | 138 |
| ❌ convert失败 | 45 |
| ⚠ 输出不一致 (DIFF) | 150 |
| ⊘ 黑名单 (blacklist) | 98 |
| ✅ 已完成 (PASS) | 214 |
| **总计** | **645** |

### ❌ 编译失败

> C++编译失败或build问题

[ ] blockdata_named (C++编译失败)
[ ] blockdata_unnamed (C++编译失败)
[ ] call_grids3_para (C++编译失败)
[ ] call_matmul_para (C++编译失败)
[ ] call_subroutine_stmt_2 (C++编译失败)
[ ] call_subroutine_stmt_3 (C++编译失败)
[ ] call_subroutine_stmt_4 (C++编译失败)
[ ] case_as_var (C++编译失败)
[ ] character_assign (C++编译失败)
[ ] comments (C++编译失败)
[ ] common_blockdata_multifile (C++编译失败)
[ ] common_equivalence_simple_6 (C++编译失败)
[ ] common_name_clash_3 (C++编译失败)
[ ] common_save_members (C++编译失败)
[ ] commonymous (C++编译失败)
[ ] comp_to_real (C++编译失败)
[ ] compex2realdouble (C++编译失败)
[ ] compexOP (C++编译失败)
[ ] complex1 (C++编译失败)
[ ] complex2 (C++编译失败)
[ ] contains_conflict_name (C++编译失败)
[ ] contains_func_in_if (C++编译失败)
[ ] contains_func_in_sub (C++编译失败)
[ ] contains_func_in_sub2 (C++编译失败)
[ ] contains_sub_in_if2 (C++编译失败)
[ ] contains_sub_in_sub (C++编译失败)
[ ] contains_sub_in_sub2 (C++编译失败)
[ ] cray_pointer2 (C++编译失败)
[ ] cray_pointer4 (C++编译失败)
[ ] cray_pointer5 (C++编译失败)
[ ] cray_pointer6 (C++编译失败)
[ ] cray_pointer_basic (C++编译失败)
[ ] data_16 (C++编译失败)
[ ] data_17 (C++编译失败)
[ ] data_19 (C++编译失败)
[ ] data_32 (C++编译失败)
[ ] data_double_from_double_and_float (C++编译失败)
[ ] data_string (C++编译失败)
[ ] decl_before_if (C++编译失败)
[ ] derived_type_default_init (C++编译失败)
[ ] dimensions (C++编译失败)
[ ] dmaxANDdmint (C++编译失败)
[ ] do_label (C++编译失败)
[ ] dot_product (C++编译失败)
[ ] dynamic_parameters_4 (C++编译失败)
[ ] elemental_function (C++编译失败)
[ ] entry_and_stmt (C++编译失败)
[ ] entry_fun_2 (C++编译失败)
[ ] entry_sub_3 (C++编译失败)
[ ] equivalence (C++编译失败)
[ ] errno (C++编译失败)
[ ] exp (C++编译失败)
[ ] external_arg_function (C++编译失败)
[ ] external_arg_non_const (C++编译失败)
[ ] f90_func_contains_func (C++编译失败)
[ ] f90_initialized_data_objects (C++编译失败)
[ ] f90_module1 (C++编译失败)
[ ] f90_module2 (C++编译失败)
[ ] f90_module3 (C++编译失败)
[ ] f90_module_for_each_entry (C++编译失败)
[ ] f90_no_head_space (C++编译失败)
[ ] f90_open_pad (C++编译失败)
[ ] f90_pointer_allocate (C++编译失败)
[ ] f90_pointer_deallocate (C++编译失败)
[ ] f90_pointer_nullify (C++编译失败)
[ ] fem_str_operator1 (C++编译失败)
[ ] func_in_if_cond (C++编译失败)
[ ] function_calls_with_its_name_as_arg (C++编译失败)
[ ] getfilein (C++编译失败)
[ ] goto_assigned_2 (C++编译失败)
[ ] goto_forms (C++编译失败)
[ ] goto_spaghetti (C++编译失败)
[ ] goto_target_before_else (C++编译失败)
[ ] hollerith_repeat (C++编译失败)
[ ] huge (C++编译失败)
[ ] ibclr (C++编译失败)
[ ] ibset (C++编译失败)
[ ] integer_character (C++编译失败)
[ ] interface (C++编译失败)
[ ] interface_block (C++编译失败)
[ ] internal_procedure (C++编译失败)
[ ] intrinsic_func_ishft (C++编译失败)
[ ] intrinsic_func_ishft_2 (C++编译失败)
[ ] intrinsics_anint (C++编译失败)
[ ] intrinsics_as_actual_arg (C++编译失败)
[ ] lack_para (C++编译失败)
[ ] len_trim (C++编译失败)
[ ] long_lines (C++编译失败)
[ ] matmul (C++编译失败)
[ ] matmul_real (C++编译失败)
[ ] mismatch_args (C++编译失败)
[ ] module_access (C++编译失败)
[ ] module_contains (C++编译失败)
[ ] module_simple (C++编译失败)
[ ] module_use_only (C++编译失败)
[ ] module_use_rename (C++编译失败)
[ ] nested_select_if_demo (C++编译失败)
[ ] optional_arg (C++编译失败)
[ ] parameter_for_arg_and_cmn_dim (C++编译失败)
[ ] parameter_has_function (C++编译失败)
[ ] parameter_save (C++编译失败)
[ ] passing_arrays (C++编译失败)
[ ] passing_arrays_2 (C++编译失败)
[ ] passing_strings (C++编译失败)
[ ] pointer_target (C++编译失败)
[ ] pure_function (C++编译失败)
[ ] recursive_subroutine (C++编译失败)
[ ] return_char (C++编译失败)
[ ] select_case (C++编译失败)
[ ] select_case1 (C++编译失败)
[ ] select_case2 (C++编译失败)
[ ] select_case_example (C++编译失败)
[ ] sequence_type (C++编译失败)
[ ] sf (C++编译失败)
[ ] sizeof (C++编译失败)
[ ] slice2 (C++编译失败)
[ ] slice_open_range (C++编译失败)
[ ] stmt_with_goto (C++编译失败)
[ ] str_addends_begin (C++编译失败)
[ ] string_assign_to_slice (C++编译失败)
[ ] string_compare (C++编译失败)
[ ] string_spanning_continuation_lines (C++编译失败)
[ ] sub_star (C++编译失败)
[ ] subroutine_4 (C++编译失败)
[ ] subroutine_7 (C++编译失败)
[ ] subroutine_9 (C++编译失败)
[ ] sum (C++编译失败)
[ ] toreal (C++编译失败)
[ ] transfer1 (C++编译失败)
[ ] transfer2 (C++编译失败)
[ ] transfer3 (C++编译失败)
[ ] transfer_with_literal (C++编译失败)
[ ] transpose (C++编译失败)
[ ] triple_3d (C++编译失败)
[ ] triple_3d_common (C++编译失败)
[ ] use_module (C++编译失败)
[ ] using_intrinsics (C++编译失败)
[ ] write_format (C++编译失败)

### ❌ convert失败

> Fortran→C++转换失败

[ ] automatic_array (convert失败)
[ ] call_fortran_or_para (convert失败)
[ ] ccos (convert失败)
[ ] clog (convert失败)
[ ] compexREAL (convert失败)
[ ] complex_arg_demo (convert失败)
[ ] complex_basic (convert失败)
[ ] complex_bug (convert失败)
[ ] complex_called (convert失败)
[ ] complex_compare_integer (convert失败)
[ ] complex_example (convert失败)
[ ] complex_to_scalar (convert失败)
[ ] conjg (convert失败)
[ ] const_expressions (convert失败)
[ ] cosh (convert失败)
[ ] cray_f90_pointer_mix (convert失败)
[ ] cray_pointer_equivalence (convert失败)
[ ] csqrt (convert失败)
[ ] derived_type_nested (convert失败)
[ ] do_while (convert失败)
[ ] doc_data_type_star (convert失败)
[ ] double2compexdouble (convert失败)
[ ] dynamic_parameters_3 (convert失败)
[ ] entry_data_hollerith_bug (convert失败)
[ ] entry_fun_3 (convert失败)
[ ] equal_operands (convert失败)
[ ] exit_cycle_named (convert失败)
[ ] f90_struct (convert失败)
[ ] fem_ieor (convert失败)
[ ] function_no_arg_with_common_in_expression (convert失败)
[ ] iand (convert失败)
[ ] identifier_prefix (convert失败)
[ ] imag (convert失败)
[ ] kind_parameter (convert失败)
[ ] loop_do1 (convert失败)
[ ] loop_do2 (convert失败)
[ ] matmul_complex (convert失败)
[ ] neqv_priority (convert失败)
[ ] operator_overload (convert失败)
[ ] parameters_2 (convert失败)
[ ] real_array_example (convert失败)
[ ] string_array (convert失败)
[ ] vector_difference (convert失败)
[ ] volatile (convert失败)
[ ] where_construct (convert失败)

### ⚠ 输出不一致 (DIFF)

> Fortran与C++输出不匹配

[ ] arg_mismatch_kind (输出不一致)
[ ] arg_mismatch_type (输出不一致)
[ ] array_example (输出不一致)
[ ] array_in_common_startwith_0 (输出不一致)
[ ] array_operations (Fortran运行时崩溃)
[ ] array_origin (输出不一致)
[ ] assign_goto (输出不一致)
[ ] assign_stmt_1 (输出不一致)
[ ] assign_stmt_2 (输出不一致)
[ ] cexp (输出不一致)
[ ] character_1_array_passing (输出不一致)
[ ] character_1_f90 (输出不一致)
[ ] character_array_in_common (输出不一致)
[ ] character_function (输出不一致)
[ ] character_function_2 (输出不一致)
[ ] combine_decl_1 (输出不一致)
[ ] common_equivalence_1 (输出不一致)
[ ] common_equivalence_2 (输出不一致)
[ ] common_equivalence_3 (输出不一致)
[ ] common_equivalence_4 (输出不一致)
[ ] common_equivalence_5 (输出不一致)
[ ] common_equivalence_simple_1 (输出不一致)
[ ] common_equivalence_simple_2 (输出不一致)
[ ] common_equivalence_simple_3 (输出不一致)
[ ] common_equivalence_simple_4 (输出不一致)
[ ] common_equivalence_simple_5 (输出不一致)
[ ] common_multifile_layouts (输出不一致)
[ ] common_name_clash (输出不一致)
[ ] common_name_clash_2 (输出不一致)
[ ] common_symbol_names (输出不一致)
[ ] common_variants (输出不一致)
[ ] complex (输出不一致)
[ ] complex3 (输出不一致)
[ ] complex_func (输出不一致)
[ ] contains_sub_in_if (输出不一致)
[ ] contains_sub_in_if_loc (输出不一致)
[ ] conv_recipe (输出不一致)
[ ] cray_pointer1 (输出不一致)
[ ] cray_pointer3 (输出不一致)
[ ] cray_pointer_common (输出不一致)
[ ] cray_pointer_common_equivalence (输出不一致)
[ ] data_07 (输出不一致)
[ ] data_12 (输出不一致)
[ ] data_13 (输出不一致)
[ ] data_15 (输出不一致)
[ ] data_20 (输出不一致)
[ ] data_22 (输出不一致)
[ ] data_23 (输出不一致)
[ ] data_24 (输出不一致)
[ ] data_25 (输出不一致)
[ ] data_28 (输出不一致)
[ ] data_29 (输出不一致)
[ ] data_30 (输出不一致)
[ ] data_31 (输出不一致)
[ ] data_byte (输出不一致)
[ ] data_trans (输出不一致)
[ ] direct_io2 (输出不一致)
[ ] dynamic_parameters_1 (输出不一致)
[ ] dynamic_parameters_5 (输出不一致)
[ ] entry_have_goto (输出不一致)
[ ] entry_sub_1 (输出不一致)
[ ] entry_sub_2 (输出不一致)
[ ] equivalence_01 (输出不一致)
[ ] equivalence_02 (输出不一致)
[ ] equivalence_03 (输出不一致)
[ ] equivalence_04 (输出不一致)
[ ] equivalence_05 (输出不一致)
[ ] equivalence_07 (输出不一致)
[ ] equivalence_08 (输出不一致)
[ ] equivalence_09 (输出不一致)
[ ] equivalence_10 (输出不一致)
[ ] equivalence_11 (输出不一致)
[ ] equivalence_12 (输出不一致)
[ ] equivalence_data (输出不一致)
[ ] equivalence_repeated (输出不一致)
[ ] external_arg_layers (输出不一致)
[ ] external_arg_pass_call (输出不一致)
[ ] external_arg_simple (输出不一致)
[ ] external_arg_subroutine (输出不一致)
[ ] f90_array (输出不一致)
[ ] f90_assign_array_at_decl (输出不一致)
[ ] f90_assign_at_declare (输出不一致)
[ ] f90_assign_char_at_decl (输出不一致)
[ ] f90_assign_character_array_at_decl (输出不一致)
[ ] f90_character_dim_and_size (输出不一致)
[ ] f90_line_breaker_and_comment (输出不一致)
[ ] f90_multi_attribute (输出不一致)
[ ] f90_multi_attribute2 (输出不一致)
[ ] f90_multi_lines_sub_name (输出不一致)
[ ] f90_pointer_associate (输出不一致)
[ ] f90_pointer_slice (输出不一致)
[ ] format (输出不一致)
[ ] generic_interface (输出不一致)
[ ] goto_assigned_1 (输出不一致)
[ ] hollerith_data (输出不一致)
[ ] hollerith_data2 (输出不一致)
[ ] hollerith_disruptor (输出不一致)
[ ] hollerith_space (输出不一致)
[ ] if_arithmetic (输出不一致)
[ ] if_cond_if_arithmetic (输出不一致)
[ ] if_spaghetti (输出不一致)
[ ] implied_external_arg_sub (输出不一致)
[ ] implied_external_arg_sub_2 (输出不一致)
[ ] include_test (输出不一致)
[ ] init_example (输出不一致)
[ ] inquire (输出不一致)
[ ] inquire_extended (输出不一致)
[ ] int_initialized_of_long (输出不一致)
[ ] integer_str (输出不一致)
[ ] loc (输出不一致)
[ ] open_action (输出不一致)
[ ] ops (输出不一致)
[ ] parameter_save_common (输出不一致)
[ ] parameters_recursive (输出不一致)
[ ] parameters_recursive_2 (输出不一致)
[ ] pass_array_slice (输出不一致)
[ ] pass_character (输出不一致)
[ ] pause (输出不一致)
[ ] pause_demo (输出不一致)
[ ] power (输出不一致)
[ ] power_2 (输出不一致)
[ ] random_number (输出不一致)
[ ] read_end (输出不一致)
[ ] read_end_empty (输出不一致)
[ ] read_end_err (输出不一致)
[ ] read_fmt_past_end_of_line (输出不一致)
[ ] read_iostat_end_err_1 (输出不一致)
[ ] read_iostat_end_err_2 (输出不一致)
[ ] read_iostat_from_file (输出不一致)
[ ] read_iostat_from_string (输出不一致)
[ ] read_test_1 (输出不一致)
[ ] read_test_1_iostat (输出不一致)
[ ] read_test_3 (输出不一致)
[ ] save_equivalence_1 (输出不一致)
[ ] seperate_line (输出不一致)
[ ] sind (输出不一致)
[ ] slice1 (输出不一致)
[ ] string_concat (输出不一致)
[ ] subroutine_3 (输出不一致)
[ ] subroutine_6 (输出不一致)
[ ] subroutine_8 (输出不一致)
[ ] tab_syndrome (输出不一致)
[ ] trim (输出不一致)
[ ] unformatted_experiments (输出不一致)
[ ] write (输出不一致)
[ ] write_1 (输出不一致)
[ ] write_cref (输出不一致)
[ ] write_read_unformatted (输出不一致)
[ ] write_star (输出不一致)
[ ] write_star_real_star_4 (输出不一致)

### ⊘ 黑名单

> gfortran/convert/diff 黑名单，当前不纳入开发

[ ] addIntSize (gfortran黑名单)
[ ] arg_mismatch_external (convert黑名单)
[ ] arg_mismatch_fewer (diff黑名单)
[ ] array_constructor (convert黑名单)
[ ] array_intrinsics (convert黑名单)
[ ] array_ops (convert黑名单)
[ ] array_slice (convert黑名单)
[ ] assumed_shape_array (convert黑名单)
[ ] atan2 (convert黑名单)
[ ] boz (convert黑名单)
[ ] cabs (convert黑名单)
[ ] call_func_var_pointer (convert黑名单)
[ ] call_no_var_func (convert黑名单)
[ ] char2function (convert黑名单)
[ ] char_EQ_long (convert黑名单)
[ ] character_assign_star1 (convert黑名单)
[ ] character_assign_star1_f90 (convert黑名单)
[ ] character_func (convert黑名单)
[ ] character_function_3 (convert黑名单)
[ ] character_integer (convert黑名单)
[ ] comm_EQ_name (convert黑名单)
[ ] common_multifile_b (convert黑名单)
[ ] common_pointer (convert黑名单)
[ ] const_char2char (convert黑名单)
[ ] contains_func_in_func (convert黑名单)
[ ] contains_sub_in_func (convert黑名单)
[ ] data_08 (convert黑名单)
[ ] data_09 (convert黑名单)
[ ] data_10 (convert黑名单)
[ ] data_18 (convert黑名单)
[ ] data_27 (convert黑名单)
[ ] data_implied_do (convert黑名单)
[ ] data_str_arr (convert黑名单)
[ ] data_types (convert黑名单)
[ ] dcmplx (convert黑名单)
[ ] ddim (convert黑名单)
[ ] derived_type (convert黑名单)
[ ] dimag (convert黑名单)
[ ] dint (convert黑名单)
[ ] dreal (convert黑名单)
[ ] entry_fun_1 (convert黑名单)
[ ] equivalence_06 (convert黑名单)
[ ] equivalence_13 (convert黑名单)
[ ] equivalence_14 (convert黑名单)
[ ] forall_construct (convert黑名单)
[ ] format_pe (convert黑名单)
[ ] function_no_arg (convert黑名单)
[ ] hexadecimal (convert黑名单)
[ ] hollerith (convert黑名单)
[ ] hollerith_literal (convert黑名单)
[ ] include (convert黑名单)
[ ] integer_eq_character (convert黑名单)
[ ] intent_attribute (convert黑名单)
[ ] intrinsics_extra (convert黑名单)
[ ] intrinsics_iargc_getarg (convert黑名单)
[ ] intrinsics_legacy (convert黑名单)
[ ] namelist (diff黑名单)
[ ] namelist_f90 (diff黑名单)
[ ] open_pad_iostat (convert黑名单)
[ ] open_recl_direct (convert黑名单)
[ ] open_status (diff黑名单)
[ ] openFile (diff黑名单)
[ ] param_mismatch (convert黑名单)
[ ] passing_cray (convert黑名单)
[ ] point_chage (convert黑名单)
[ ] pointee_character (convert黑名单)
[ ] pointee_undeclared (convert黑名单)
[ ] pointer_with_double_precision (convert黑名单)
[ ] read_fmt_double (convert黑名单)
[ ] read_fmt_real (diff黑名单)
[ ] read_fmt_slash (diff黑名单)
[ ] read_fmt_string (diff黑名单)
[ ] read_fmt_x (diff黑名单)
[ ] read_format (diff黑名单)
[ ] read_i (convert黑名单)
[ ] read_implied_do_1 (diff黑名单)
[ ] read_lines (diff黑名单)
[ ] read_star (diff黑名单)
[ ] read_star_empty (diff黑名单)
[ ] read_star_integer (diff黑名单)
[ ] read_star_print_star (diff黑名单)
[ ] read_unformatted_str_arr (convert黑名单)
[ ] real_hollerith (convert黑名单)
[ ] recursive_subroutine_f90 (convert黑名单)
[ ] reshape (convert黑名单)
[ ] sbut11 (convert黑名单)
[ ] sizeRev (convert黑名单)
[ ] statement_function (convert黑名单)
[ ] string_array_declarations (convert黑名单)
[ ] string_sub_array_passing (convert黑名单)
[ ] strings_size_dim (convert黑名单)
[ ] strings_size_dim_data (convert黑名单)
[ ] structure_record (convert黑名单)
[ ] wall_time (convert黑名单)
[ ] write_double (convert黑名单)
[ ] write_extra_parentheses (convert黑名单)
[ ] write_fmt_double (convert黑名单)
[ ] write_stmt_1 (convert黑名单)

### ✅ 已完成 (PASS)

> 测试通过

[x] 2int
[x] add_dp_integer
[x] add_real_integer
[x] add_reals
[x] add_strings
[x] adjustl
[x] adjustr
[x] allocatable
[x] allocatable_f90
[x] alter_return_in_entry (入口+交替返回)
[x] alternate_return_3labels
[x] alternate_return_mixed
[x] alternate_return_save (类型声明修复: 增加 integer call_count)
[x] and
[x] arg_mismatch_extra
[x] arg_mismatch_scalar_array (C++编译失败)
[x] arg_mismatch_string (C++编译失败)
[x] arr_float_2
[x] array_assign
[x] array_declaration_1
[x] array_declaration_2
[x] array_declaration_3
[x] array_in_abs
[x] assign_to_array_elements
[x] atand
[x] backspace
[x] btest
[x] call_amin1_para
[x] call_mod
[x] call_wloop_para
[x] ceiling
[x] character_assign_star2
[x] comment_out_of_function
[x] common_0
[x] common_1
[x] common_2
[x] common_3
[x] common_4
[x] common_5
[x] common_multifile_a
[x] commons_in_single_line
[x] confusing_var_names
[x] const_analysis_1
[x] const_analysis_2
[x] const_expressions_2
[x] cosd
[x] cycle_exit
[x] data_01
[x] data_02
[x] data_03
[x] data_04
[x] data_05
[x] data_06
[x] data_11
[x] data_14
[x] data_21
[x] data_26
[x] data_type_star
[x] dcos
[x] decl_and_data
[x] dependency_cycle
[x] dfloat
[x] dim
[x] dim_with_parameter
[x] direct_io1
[x] dmax1
[x] do_empty
[x] do_enddo
[x] do_infinite
[x] do_ix_num
[x] do_variable_passed
[x] dostep
[x] double_literal
[x] dp_example
[x] dsin_example
[x] dtanh
[x] dynamic_parameters_2
[x] entry_and_format_label
[x] equivalence_mixed
[x] equivalence_with_common
[x] erf
[x] f90_multi_line_string
[x] f90_ne_token
[x] f90_semicolon
[x] f90_seperate_line
[x] fem_str_operator
[x] floor
[x] flush
[x] flush_external
[x] flush_intrinsic
[x] format_escape
[x] format_nested
[x] format_quote_syndrome
[x] format_stmt_1
[x] format_str_blank_str
[x] format_used_twice
[x] formats
[x] function_data_type_in_body
[x] function_two_returns_1
[x] function_two_returns_2
[x] function_write
[x] goto_back
[x] goto_computed
[x] goto_last_do
[x] identifier_lack
[x] idim
[x] ieor
[x] if_else_endif
[x] if_elseif_else_endif
[x] if_endif
[x] if_name_test
[x] if_write
[x] ifix
[x] implicit_integer_a
[x] implicit_ranges
[x] implied_program
[x] implied_trailing_program
[x] inquire_opened
[x] int_literal_eq_int_literal
[x] integer
[x] integer_star_2_array
[x] intrinsic_func_iand
[x] intrinsic_with_data_type
[x] intrinsics_dlog10
[x] invalidOctalDigit
[x] ior
[x] label_format
[x] logical_a_or_b
[x] logical_eqv_neqv
[x] logical_ops
[x] logical_star_4
[x] main_cmn_indirect
[x] max0
[x] max_op
[x] maxval
[x] min0
[x] mod_integers
[x] msig
[x] non_advancing_io
[x] not
[x] open_blank
[x] open_chain
[x] open_delim
[x] open_position
[x] open_position_action
[x] open_replace
[x] open_write_read
[x] open_write_read_2
[x] or
[x] overload
[x] param_with_bracket
[x] parameter
[x] parameter_0x
[x] parameter_n
[x] pass_int_for_char
[x] passing_const_var
[x] print
[x] read_char_to_integer
[x] read_end_err_star_double
[x] read_err
[x] read_rec_iostat
[x] read_test_2
[x] real_array_sum
[x] RealFem
[x] rewind
[x] save_0
[x] save_1
[x] save_2
[x] save_3
[x] scopes_1
[x] scopes_2
[x] scopes_3
[x] scopes_4
[x] semicolon
[x] semicolon_example
[x] sign
[x] SizeAndSize
[x] std_max
[x] stop_bare
[x] stop_integer
[x] stop_string
[x] stream_io
[x] string_common_dims
[x] sub_fun_1
[x] sub_fun_3
[x] sub_nums_size_capacity
[x] subroutine_1
[x] subroutine_2
[x] subroutine_5
[x] subroutine_write_iunit
[x] subroutine_zero
[x] time
[x] type
[x] unused_arg_implicit_none
[x] unused_args
[x] write_advance
[x] write_err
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
[x] write_real
[x] write_star_real_star_8
[x] xor

