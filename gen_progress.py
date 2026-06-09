#!/usr/bin/env python3
"""Generate PROGRESS.md with ALL test files mapped to features."""
import json, os, re
from pathlib import Path
from collections import defaultdict

ROOT = Path("/home/lurker/playground/deepf2cpp")
TEST = ROOT / "test"
BLACKLIST_PATH = ROOT / "run_blacklist.json"

# Load blacklist
with open(BLACKLIST_PATH) as f:
    bl = json.load(f)
gfortran_bl = set(bl.get("gfortran", []))
convert_bl = set(bl.get("convert", []))
build_bl = set(bl.get("build", []))
diff_bl = set(bl.get("diff", []))

# Get all test files
test_files = sorted(
    p.stem for p in TEST.glob("*.f") if p.name != "CMakeLists.txt"
) + sorted(
    p.stem for p in TEST.glob("*.f90") if p.name != "CMakeLists.txt"
)
test_files = sorted(set(test_files))

def status(name):
    if name in convert_bl: return "⊘ CONVERT"
    if name in build_bl: return "⊘ BUILD"
    if name in diff_bl: return "⊘ DIFF"
    if name in gfortran_bl: return "⏳ GFORTRAN"
    return ""

def is_excluded(name):
    return name in convert_bl or name in build_bl or name in diff_bl

def is_blocked(name):
    return name in gfortran_bl

def is_valid(name):
    return not is_excluded(name) and not is_blocked(name)

# ── Categorize files by feature ──
categories = defaultdict(lambda: defaultdict(list))

for name in test_files:
    s = status(name)
    tag = f" ({s})" if s else ""
    item = f"`test/{name}.f`" if (TEST / f"{name}.f").exists() else f"`test/{name}.f90`"
    entry = f"{item}{tag}"

    n = name.lower()

    # ── OUTPUT (highest priority) ──
    if n.startswith("print"):
        categories["O1-PRINT"]["PRINT 基本"].append(entry)
    elif n.startswith("write_"):
        if "implied_do" in n:
            categories["O3-WRITE-IMPLIED-DO"]["WRITE 隐含DO"].append(entry)
        elif "internal" in n:
            categories["O4-WRITE-INTERNAL"]["内部WRITE"].append(entry)
        elif "fmt" in n or "double" in n:
            categories["O2-WRITE-FORMATTED"]["WRITE 格式化"].append(entry)
        elif "err" in n:
            categories["O2-WRITE-FORMATTED"]["WRITE ERR="].append(entry)
        elif "iostat" in n:
            categories["O2-WRITE-FORMATTED"]["WRITE IOSTAT="].append(entry)
        elif "star" in n:
            categories["O2-WRITE-FORMATTED"]["WRITE 列表定向"].append(entry)
        elif "advance" in n:
            categories["O2-WRITE-FORMATTED"]["WRITE ADVANCE="].append(entry)
        elif "read_end_err" in n or "read_unformatted" in n:
            categories["O2-WRITE-FORMATTED"]["WRITE 混合I/O"].append(entry)
        elif "cref" in n or "name" in n or "pow" in n or "extra" in n or "stmt_1" in n:
            categories["O2-WRITE-FORMATTED"]["WRITE 边缘场景"].append(entry)
        else:
            categories["O2-WRITE-FORMATTED"]["WRITE 其他"].append(entry)
    elif n == "write":
        categories["O2-WRITE-FORMATTED"]["WRITE 基本"].append(entry)

    # ── FORMAT ──
    elif n.startswith("format"):
        if "pe" in n: categories["O5-FORMAT"]["FORMAT P/E缩放"].append(entry)
        elif "escape" in n: categories["O5-FORMAT"]["FORMAT 转义"].append(entry)
        elif "nested" in n: categories["O5-FORMAT"]["FORMAT 嵌套"].append(entry)
        elif "quote" in n: categories["O5-FORMAT"]["FORMAT 引号"].append(entry)
        elif "stmt" in n: categories["O5-FORMAT"]["FORMAT 语句"].append(entry)
        elif "str_blank" in n: categories["O5-FORMAT"]["FORMAT 字符串空白"].append(entry)
        elif "used_twice" in n: categories["O5-FORMAT"]["FORMAT 复用"].append(entry)
        else: categories["O5-FORMAT"]["FORMAT 基本"].append(entry)
    elif n.startswith("formats"):
        categories["O5-FORMAT"]["FORMAT 多语句"].append(entry)
    elif n.startswith("label_format"):
        categories["O5-FORMAT"]["FORMAT 标签"].append(entry)

    # ── READ (input) ──
    elif n.startswith("read_"):
        if "implied_do" in n:
            categories["I1-READ"]["READ 隐含DO"].append(entry)
        elif "end" in n or "err" in n or "iostat" in n:
            categories["I1-READ"]["READ END/ERR/IOSTAT"].append(entry)
        elif "fmt" in n:
            categories["I1-READ"]["READ 格式化"].append(entry)
        elif "star" in n:
            categories["I1-READ"]["READ 列表定向"].append(entry)
        elif "char" in n:
            categories["I1-READ"]["READ 字符转换"].append(entry)
        elif "lines" in n:
            categories["I1-READ"]["READ 多行"].append(entry)
        elif "rec" in n:
            categories["I1-READ"]["READ 记录"].append(entry)
        elif "unformatted" in n:
            categories["I1-READ"]["READ 非格式化"].append(entry)
        else:
            categories["I1-READ"]["READ 基本"].append(entry)

    # ── I/O file operations ──
    elif n.startswith("open"):
        if "recl" in n or "direct" in n: categories["I2-FILE-OPS"]["OPEN ACCESS/RECL"].append(entry)
        elif "pad" in n: categories["I2-FILE-OPS"]["OPEN PAD"].append(entry)
        elif "status" in n: categories["I2-FILE-OPS"]["OPEN STATUS"].append(entry)
        elif "blank" in n: categories["I2-FILE-OPS"]["OPEN BLANK"].append(entry)
        elif "delim" in n: categories["I2-FILE-OPS"]["OPEN DELIM"].append(entry)
        elif "action" in n: categories["I2-FILE-OPS"]["OPEN ACTION"].append(entry)
        elif "position" in n: categories["I2-FILE-OPS"]["OPEN POSITION"].append(entry)
        elif "replace" in n: categories["I2-FILE-OPS"]["OPEN REPLACE"].append(entry)
        elif "chain" in n: categories["I2-FILE-OPS"]["OPEN 链式"].append(entry)
        elif "write_read" in n: categories["I2-FILE-OPS"]["OPEN 读写"].append(entry)
        else: categories["I2-FILE-OPS"]["OPEN 基本"].append(entry)
    elif n.startswith("close"):
        categories["I2-FILE-OPS"]["CLOSE"].append(entry)
    elif n.startswith("rewind"):
        categories["I2-FILE-OPS"]["REWIND"].append(entry)
    elif n.startswith("backspace"):
        categories["I2-FILE-OPS"]["BACKSPACE"].append(entry)
    elif n.startswith("endfile"):
        categories["I2-FILE-OPS"]["ENDFILE"].append(entry)
    elif n.startswith("inquire"):
        categories["I2-FILE-OPS"]["INQUIRE"].append(entry)
    elif n.startswith("flush"):
        categories["I2-FILE-OPS"]["FLUSH"].append(entry)
    elif n.startswith("namelist"):
        categories["I2-FILE-OPS"]["NAMELIST"].append(entry)
    elif n.startswith("direct_io"):
        categories["I2-FILE-OPS"]["直接访问I/O"].append(entry)
    elif n.startswith("stream_io"):
        categories["I2-FILE-OPS"]["STREAM I/O"].append(entry)
    elif n.startswith("non_advancing"):
        categories["I2-FILE-OPS"]["非推进I/O"].append(entry)
    elif n.startswith("unformatted"):
        categories["I2-FILE-OPS"]["非格式化I/O"].append(entry)

    # ── PROGRAM / implied program ──
    elif n.startswith("implied_program") or n.startswith("implied_trail"):
        categories["P1-PROGRAM"]["隐含PROGRAM"].append(entry)
    elif n == "comment_out_of_function":
        categories["P1-PROGRAM"]["PROGRAM 边缘"].append(entry)

    # ── SUBROUTINE ──
    elif n.startswith("subroutine"):
        categories["P2-SUBROUTINE"]["SUBROUTINE"].append(entry)
    elif n.startswith("call_subroutine"):
        categories["P2-SUBROUTINE"]["CALL SUBROUTINE"].append(entry)
    elif n.startswith("sub_star"):
        categories["P2-SUBROUTINE"]["SUBROUTINE *"].append(entry)
    elif n.startswith("sub_fun"):
        categories["P2-SUBROUTINE"]["SUBROUTINE+FUNCTION"].append(entry)
    elif n.startswith("sub_nums"):
        categories["P2-SUBROUTINE"]["SUBROUTINE 数组参数"].append(entry)
    elif n.startswith("subroutine_zero"):
        categories["P2-SUBROUTINE"]["SUBROUTINE 零参"].append(entry)

    # ── FUNCTION ──
    elif n.startswith("function_"):
        if "no_arg" in n: categories["P3-FUNCTION"]["FUNCTION 无参"].append(entry)
        elif "two_returns" in n: categories["P3-FUNCTION"]["FUNCTION 多返回"].append(entry)
        elif "data_type" in n: categories["P3-FUNCTION"]["FUNCTION 类型声明"].append(entry)
        elif "write" in n: categories["P3-FUNCTION"]["FUNCTION 含I/O"].append(entry)
        elif "call" in n: categories["P3-FUNCTION"]["FUNCTION 自调用"].append(entry)
        else: categories["P3-FUNCTION"]["FUNCTION 基本"].append(entry)
    elif n.startswith("character_func"):
        categories["P3-FUNCTION"]["FUNCTION 字符返回"].append(entry)
    elif n.startswith("complex_func"):
        categories["P3-FUNCTION"]["FUNCTION 复数返回"].append(entry)
    elif n.startswith("func_in_if"):
        categories["P3-FUNCTION"]["FUNCTION 条件中"].append(entry)
    elif n.startswith("return_char"):
        categories["P3-FUNCTION"]["FUNCTION 返回字符"].append(entry)
    elif n.startswith("char2function"):
        categories["P3-FUNCTION"]["FUNCTION 字符参数"].append(entry)

    # ── BLOCK DATA ──
    elif n.startswith("blockdata"):
        categories["P4-BLOCKDATA"]["BLOCK DATA"].append(entry)

    # ── ENTRY ──
    elif n.startswith("entry"):
        categories["P5-ENTRY"]["ENTRY"].append(entry)

    # ── EXTERNAL / INTRINSIC ──
    elif n.startswith("external_arg"):
        categories["P6-EXTERNAL"]["EXTERNAL 实参"].append(entry)
    elif n.startswith("implied_external"):
        categories["P6-EXTERNAL"]["隐含EXTERNAL"].append(entry)
    elif n.startswith("using_intrinsics"):
        categories["P7-INTRINSIC"]["INTRINSIC"].append(entry)
    elif n.startswith("intrinsic_"):
        categories["P7-INTRINSIC"]["内建函数调用"].append(entry)
    elif n.startswith("intrinsics_"):
        if "anint" in n: categories["P7-INTRINSIC"]["内建 AINT/ANINT"].append(entry)
        elif "as_actual" in n: categories["P7-INTRINSIC"]["内建作实参"].append(entry)
        elif "dlog10" in n: categories["P7-INTRINSIC"]["内建 LOG10"].append(entry)
        elif "extra" in n: categories["P7-INTRINSIC"]["内建 扩展"].append(entry)
        elif "iargc" in n: categories["P7-INTRINSIC"]["内建 IARGC"].append(entry)
        elif "legacy" in n: categories["P7-INTRINSIC"]["内建 遗留"].append(entry)
        else: categories["P7-INTRINSIC"]["内建 其他"].append(entry)

    # ── Data types ──
    elif n.startswith("integer"):
        if "star_2" in n: categories["D1-INTEGER"]["INTEGER*2"].append(entry)
        elif "character" in n: categories["D1-INTEGER"]["INTEGER↔CHARACTER"].append(entry)
        elif "eq_character" in n: categories["D1-INTEGER"]["INTEGER=CHARACTER"].append(entry)
        elif "str" in n: categories["D1-INTEGER"]["INTEGER 字符串"].append(entry)
        elif "eq_" in n: categories["D1-INTEGER"]["INTEGER 比较"].append(entry)
        else: categories["D1-INTEGER"]["INTEGER 基本"].append(entry)
    elif n.startswith("addintsize") or n == "addIntSize":
        categories["D1-INTEGER"]["INTEGER*8"].append(entry)
    elif n.startswith("real_"):
        categories["D2-REAL"]["REAL"].append(entry)
    elif n.startswith("dp_example") or n.startswith("double_precision") or n.startswith("double_literal"):
        categories["D3-DOUBLE"]["DOUBLE PRECISION"].append(entry)
    elif n.startswith("dfloat"):
        categories["D3-DOUBLE"]["DFLOAT"].append(entry)
    elif n.startswith("complex"):
        if "compare" in n: categories["D4-COMPLEX"]["COMPLEX 比较"].append(entry)
        elif "func" in n: categories["D4-COMPLEX"]["COMPLEX 函数"].append(entry)
        elif "arg" in n: categories["D4-COMPLEX"]["COMPLEX 参数"].append(entry)
        elif "basic" in n or n == "complex": categories["D4-COMPLEX"]["COMPLEX 基本"].append(entry)
        elif "bug" in n: categories["D4-COMPLEX"]["COMPLEX bug"].append(entry)
        elif "called" in n: categories["D4-COMPLEX"]["COMPLEX 调用"].append(entry)
        elif "example" in n: categories["D4-COMPLEX"]["COMPLEX 示例"].append(entry)
        elif "to_scalar" in n: categories["D4-COMPLEX"]["COMPLEX→标量"].append(entry)
        else: categories["D4-COMPLEX"]["COMPLEX"].append(entry)
    elif n.startswith("compex"):
        categories["D4-COMPLEX"]["COMPLEX 表达式"].append(entry)
    elif n.startswith("logical"):
        if "star_4" in n: categories["D5-LOGICAL"]["LOGICAL*4"].append(entry)
        elif "eqv" in n: categories["D5-LOGICAL"]["LOGICAL EQV/NEQV"].append(entry)
        elif "a_or_b" in n: categories["D5-LOGICAL"]["LOGICAL 运算"].append(entry)
        else: categories["D5-LOGICAL"]["LOGICAL 基本"].append(entry)
    elif n.startswith("neqv_priority"):
        categories["D5-LOGICAL"]["LOGICAL 优先级"].append(entry)
    elif n.startswith("character"):
        if "assign" in n: categories["D6-CHARACTER"]["CHARACTER 赋值"].append(entry)
        elif "function" in n: categories["D6-CHARACTER"]["CHARACTER 函数"].append(entry)
        elif "array" in n: categories["D6-CHARACTER"]["CHARACTER 数组"].append(entry)
        elif "integer" in n: categories["D6-CHARACTER"]["CHARACTER↔INTEGER"].append(entry)
        else: categories["D6-CHARACTER"]["CHARACTER 基本"].append(entry)
    elif n.startswith("const_char"):
        categories["D6-CHARACTER"]["CHARACTER 常量"].append(entry)
    elif n.startswith("char_eq"):
        categories["D6-CHARACTER"]["CHARACTER 比较"].append(entry)
    elif n.startswith("implicit"):
        categories["D7-IMPLICIT"]["IMPLICIT"].append(entry)
    elif n.startswith("parameter"):
        categories["D8-PARAMETER"]["PARAMETER"].append(entry)
    elif n.startswith("dimension"):
        categories["D9-DIMENSION"]["DIMENSION"].append(entry)
    elif n.startswith("data_type"):
        categories["D10-TYPE-DECL"]["类型声明"].append(entry)
    elif n.startswith("doc_data_type"):
        categories["D10-TYPE-DECL"]["类型声明 DOC"].append(entry)
    elif n.startswith("kind_parameter"):
        categories["D11-KIND"]["KIND参数"].append(entry)
    elif n == "type":
        categories["D11-KIND"]["TYPE 关键词"].append(entry)

    # ── COMMON ──
    elif n.startswith("common"):
        if "blockdata" in n: categories["S1-COMMON"]["COMMON+BLOCKDATA"].append(entry)
        elif "equivalence" in n: categories["S1-COMMON"]["COMMON+EQUIVALENCE"].append(entry)
        elif "multifile" in n: categories["S1-COMMON"]["COMMON 多文件"].append(entry)
        elif "pointer" in n: categories["S1-COMMON"]["COMMON+POINTER"].append(entry)
        elif "save" in n: categories["S1-COMMON"]["COMMON+SAVE"].append(entry)
        elif "symbol" in n: categories["S1-COMMON"]["COMMON 符号名"].append(entry)
        elif "name_clash" in n: categories["S1-COMMON"]["COMMON 命名冲突"].append(entry)
        elif "variant" in n: categories["S1-COMMON"]["COMMON 变体"].append(entry)
        else: categories["S1-COMMON"]["COMMON 基本"].append(entry)
    elif n.startswith("commonymous"):
        categories["S1-COMMON"]["COMMON 无名"].append(entry)
    elif n.startswith("commons_in_single"):
        categories["S1-COMMON"]["COMMON 单行声明"].append(entry)
    elif n.startswith("comm_eq"):
        categories["S1-COMMON"]["COMMON=EQUIVALENCE名"].append(entry)
    elif n.startswith("main_cmn"):
        categories["S1-COMMON"]["COMMON 间接"].append(entry)

    # ── EQUIVALENCE ──
    elif n.startswith("equivalence"):
        if "data" in n: categories["S2-EQUIVALENCE"]["EQUIVALENCE+DATA"].append(entry)
        elif "mixed" in n: categories["S2-EQUIVALENCE"]["EQUIVALENCE 混合类型"].append(entry)
        elif "repeated" in n: categories["S2-EQUIVALENCE"]["EQUIVALENCE 重复"].append(entry)
        elif "with_common" in n: categories["S2-EQUIVALENCE"]["EQUIVALENCE+COMMON"].append(entry)
        else: categories["S2-EQUIVALENCE"]["EQUIVALENCE 基本"].append(entry)

    # ── SAVE ──
    elif n.startswith("save"):
        if "equivalence" in n: categories["S3-SAVE"]["SAVE+EQUIVALENCE"].append(entry)
        else: categories["S3-SAVE"]["SAVE"].append(entry)

    # ── DATA ──
    elif n.startswith("data_"):
        if "implied_do" in n: categories["S4-DATA"]["DATA 隐含DO"].append(entry)
        elif "str_arr" in n: categories["S4-DATA"]["DATA 字符串数组"].append(entry)
        elif "byte" in n: categories["S4-DATA"]["DATA BYTE"].append(entry)
        elif "double" in n: categories["S4-DATA"]["DATA 双精度"].append(entry)
        elif "trans" in n: categories["S4-DATA"]["DATA 类型转换"].append(entry)
        elif "type_star" in n: categories["S4-DATA"]["DATA TYPE*"].append(entry)
        elif "string" in n: categories["S4-DATA"]["DATA 字符串"].append(entry)
        else: categories["S4-DATA"]["DATA 基本"].append(entry)
    elif n.startswith("decl_and_data"):
        categories["S4-DATA"]["声明+DATA"].append(entry)

    # ── Control flow ──
    elif n.startswith("goto"):
        if "assigned" in n: categories["C1-CONTROL"]["赋值GOTO"].append(entry)
        elif "computed" in n: categories["C1-CONTROL"]["计算GOTO"].append(entry)
        elif "back" in n: categories["C1-CONTROL"]["GOTO 回跳"].append(entry)
        elif "forms" in n: categories["C1-CONTROL"]["GOTO 形式"].append(entry)
        elif "last_do" in n: categories["C1-CONTROL"]["GOTO 跳出DO"].append(entry)
        elif "spaghetti" in n: categories["C1-CONTROL"]["GOTO 复杂"].append(entry)
        elif "target_before" in n: categories["C1-CONTROL"]["GOTO 标签位置"].append(entry)
        else: categories["C1-CONTROL"]["GOTO 基本"].append(entry)
    elif n.startswith("assign_goto") or n.startswith("assign_stmt"):
        categories["C1-CONTROL"]["ASSIGN语句"].append(entry)
    elif n.startswith("if_"):
        if "arithmetic" in n: categories["C2-IF"]["算术IF"].append(entry)
        elif "cond_if" in n: categories["C2-IF"]["IF条件嵌套"].append(entry)
        elif "elseif" in n: categories["C2-IF"]["IF-ELSEIF"].append(entry)
        elif "else" in n: categories["C2-IF"]["IF-ELSE"].append(entry)
        elif "endif" in n: categories["C2-IF"]["IF-ENDIF"].append(entry)
        elif "name" in n: categories["C2-IF"]["IF 命名"].append(entry)
        elif "write" in n: categories["C2-IF"]["IF 单行"].append(entry)
        elif "spaghetti" in n: categories["C2-IF"]["IF 复杂"].append(entry)
        else: categories["C2-IF"]["IF 基本"].append(entry)
    elif n.startswith("do_"):
        if "while" in n: categories["C3-DO"]["DO WHILE"].append(entry)
        elif "enddo" in n: categories["C3-DO"]["DO-ENDDO"].append(entry)
        elif "infinite" in n: categories["C3-DO"]["DO 无限"].append(entry)
        elif "label" in n: categories["C3-DO"]["DO 标签"].append(entry)
        elif "empty" in n: categories["C3-DO"]["DO 空体"].append(entry)
        elif "variable" in n: categories["C3-DO"]["DO 变量传递"].append(entry)
        elif "ix_num" in n: categories["C3-DO"]["DO 索引"].append(entry)
        else: categories["C3-DO"]["DO 基本"].append(entry)
    elif n.startswith("dostep"):
        categories["C3-DO"]["DO STEP"].append(entry)
    elif n.startswith("cycle_exit"):
        categories["C3-DO"]["CYCLE/EXIT"].append(entry)
    elif n.startswith("exit_cycle"):
        categories["C3-DO"]["EXIT/CYCLE 命名"].append(entry)
    elif n.startswith("loop_do"):
        categories["C3-DO"]["DO 嵌套"].append(entry)
    elif n.startswith("stop_"):
        categories["C4-STOP"]["STOP"].append(entry)
    elif n.startswith("pause"):
        categories["C4-STOP"]["PAUSE"].append(entry)
    elif n.startswith("select_case"):
        categories["C5-SELECT"]["SELECT CASE"].append(entry)
    elif n.startswith("case_as_var"):
        categories["C5-SELECT"]["CASE 变量名"].append(entry)
    elif n.startswith("nested_select"):
        categories["C5-SELECT"]["SELECT 嵌套"].append(entry)
    elif n.startswith("alternate_return") or n.startswith("alter_return"):
        categories["C6-ALT-RETURN"]["交替返回"].append(entry)
    elif n.startswith("stmt_with_goto"):
        categories["C1-CONTROL"]["语句+GOTO"].append(entry)
    elif n.startswith("scopes_"):
        categories["C7-SCOPE"]["作用域"].append(entry)
    elif n.startswith("recursive_subroutine"):
        categories["C8-RECURSIVE"]["递归子程序"].append(entry)

    # ── Arrays ──
    elif n.startswith("array"):
        if "declaration" in n: categories["A1-ARRAY"]["数组声明"].append(entry)
        elif "assign" in n: categories["A1-ARRAY"]["数组赋值"].append(entry)
        elif "example" in n: categories["A1-ARRAY"]["数组示例"].append(entry)
        elif "in_abs" in n: categories["A1-ARRAY"]["数组+内建"].append(entry)
        elif "in_common" in n: categories["A1-ARRAY"]["数组+COMMON"].append(entry)
        elif "origin" in n: categories["A1-ARRAY"]["数组 假定大小"].append(entry)
        elif "operations" in n: categories["A1-ARRAY"]["数组运算"].append(entry)
        elif "constructor" in n: categories["A2-ARRAY-F90"]["数组构造器"].append(entry)
        elif "intrinsics" in n: categories["A2-ARRAY-F90"]["数组内建函数"].append(entry)
        elif "ops" in n: categories["A2-ARRAY-F90"]["数组整体运算"].append(entry)
        elif "slice" in n: categories["A2-ARRAY-F90"]["数组切片"].append(entry)
        else: categories["A1-ARRAY"]["数组 其他"].append(entry)
    elif n.startswith("arr_float"):
        categories["A1-ARRAY"]["数组 浮点"].append(entry)
    elif n.startswith("assign_to_array"):
        categories["A1-ARRAY"]["数组元素赋值"].append(entry)
    elif n.startswith("passing_array"):
        categories["A1-ARRAY"]["数组传参"].append(entry)
    elif n.startswith("pass_array_slice"):
        categories["A1-ARRAY"]["数组切片传参"].append(entry)
    elif n.startswith("real_array"):
        categories["A1-ARRAY"]["实型数组"].append(entry)
    elif n.startswith("assumed_shape"):
        categories["A2-ARRAY-F90"]["假定形状数组"].append(entry)
    elif n.startswith("automatic_array"):
        categories["A2-ARRAY-F90"]["自动数组"].append(entry)
    elif n.startswith("allocatable"):
        categories["A2-ARRAY-F90"]["ALLOCATABLE"].append(entry)
    elif n.startswith("f90_array"):
        categories["A2-ARRAY-F90"]["F90数组声明"].append(entry)
    elif n.startswith("slice") and not n.startswith("slice_open"):
        categories["A1-ARRAY"]["切片"].append(entry)
    elif n.startswith("slice_open"):
        categories["A1-ARRAY"]["切片 开放范围"].append(entry)
    elif n.startswith("triple_3d"):
        categories["A1-ARRAY"]["3D数组"].append(entry)
    elif n.startswith("where_"):
        categories["A2-ARRAY-F90"]["WHERE"].append(entry)
    elif n.startswith("forall"):
        categories["A2-ARRAY-F90"]["FORALL"].append(entry)
    elif n.startswith("reshape"):
        categories["A2-ARRAY-F90"]["RESHAPE"].append(entry)
    elif n.startswith("dot_product"):
        categories["A1-ARRAY"]["DOT_PRODUCT"].append(entry)
    elif n.startswith("matmul"):
        categories["A1-ARRAY"]["MATMUL"].append(entry)
    elif n.startswith("sum") and n != "sum.f":
        pass
    elif n == "sum":
        categories["A1-ARRAY"]["SUM"].append(entry)
    elif n.startswith("transpose"):
        categories["A1-ARRAY"]["TRANSPOSE"].append(entry)
    elif n.startswith("maxval"):
        categories["A1-ARRAY"]["MAXVAL"].append(entry)

    # ── Expressions & operators ──
    elif n.startswith("add_"):
        if "reals" in n: categories["E1-EXPR"]["加法 实型"].append(entry)
        elif "real_integer" in n: categories["E1-EXPR"]["混合类型+"].append(entry)
        elif "strings" in n: categories["E1-EXPR"]["字符串拼接"].append(entry)
        elif "dp_integer" in n: categories["E1-EXPR"]["双精度+整型"].append(entry)
        else: categories["E1-EXPR"]["加法 其他"].append(entry)
    elif n == "2int":
        categories["E1-EXPR"]["2整型"].append(entry)
    elif n.startswith("and") or n.startswith("or") or n.startswith("not") or n.startswith("xor"):
        categories["E2-LOGICAL-OPS"]["逻辑运算 .AND./.OR./.NOT."].append(entry)
    elif n.startswith("equal_operands"):
        categories["E3-REL-OPS"]["关系运算"].append(entry)
    elif n.startswith("power"):
        categories["E4-POWER"]["幂运算 **"].append(entry)
    elif n.startswith("ops"):
        categories["E1-EXPR"]["运算符综合"].append(entry)
    elif n.startswith("const_exp"):
        categories["E1-EXPR"]["常量表达式"].append(entry)
    elif n.startswith("string_"):
        if "concat" in n: categories["E1-EXPR"]["字符串拼接 //"].append(entry)
        elif "compare" in n: categories["E1-EXPR"]["字符串比较"].append(entry)
        elif "spanning" in n: categories["E1-EXPR"]["字符串续行"].append(entry)
        elif "assign" in n: categories["D6-CHARACTER"]["字符串赋值"].append(entry)
        elif "array" in n: categories["D6-CHARACTER"]["字符串数组"].append(entry)
        elif "common" in n: categories["D6-CHARACTER"]["字符串+COMMON"].append(entry)
        elif "sub_array" in n: categories["D6-CHARACTER"]["字符串子数组"].append(entry)
        elif "size_dim" in n: categories["D6-CHARACTER"]["字符串尺寸"].append(entry)
        else: categories["D6-CHARACTER"]["字符串 其他"].append(entry)
    elif n.startswith("str_addends"):
        categories["E1-EXPR"]["字符串加数"].append(entry)
    elif n.startswith("int_literal_eq"):
        categories["E1-EXPR"]["整型字面量比较"].append(entry)

    # ── Intrinsic functions ──
    elif n in ("sign", "dim", "exp", "abs", "iabs", "dabs", "cabs"):
        categories["N1-MATH"]["ABS/SIGN/DIM/EXP"].append(entry)
    elif n.startswith("dim_with"):
        categories["N1-MATH"]["DIM+PARAMETER"].append(entry)
    elif n in ("idim", "ddim"):
        categories["N1-MATH"]["IDIM/DDIM"].append(entry)
    elif n.startswith("mod_"):
        categories["N1-MATH"]["MOD"].append(entry)
    elif n in ("max0", "min0", "max_op", "dmax1", "dmaxANDdmint", "std_max"):
        categories["N1-MATH"]["MAX/MIN 系列"].append(entry)
    elif n in ("sind", "cosd", "tand", "atand", "atan", "atan2"):
        categories["N2-TRIG"]["三角函数"].append(entry)
    elif n in ("dsin_example", "dcos", "dtanh"):
        categories["N2-TRIG"]["双精度三角函数"].append(entry)
    elif n in ("cexp", "ccos", "csqrt", "clog"):
        categories["N2-TRIG"]["复数数学函数"].append(entry)
    elif n in ("cosh", "sinh", "tanh"):
        categories["N2-TRIG"]["双曲函数"].append(entry)
    elif n in ("len_trim", "adjustl", "adjustr", "trim"):
        categories["N3-STRING"]["字符串内建"].append(entry)
    elif n in ("iand", "ior", "ieor", "ibclr", "ibset", "btest", "ishft", "not"):
        categories["N4-BIT"]["位操作内建"].append(entry)
    elif n in ("fem_ieor", "fem_str_operator"):
        categories["N4-BIT"]["IEOR/字符串操作"].append(entry)
    elif n in ("ifix", "imag", "conjg", "dcmplx", "dimag", "dreal", "dint", "dfloat", "comp_to_real", "toreal"):
        categories["N5-CONVERT"]["类型转换内建"].append(entry)
    elif n in ("ceiling", "floor", "huge", "erf", "errno"):
        categories["N6-MISC"]["杂项内建"].append(entry)
    elif n in ("loc", "sizeof", "sizeRev", "random_number", "time", "wall_time"):
        categories["N6-MISC"]["系统内建"].append(entry)
    elif n in ("transfer1", "transfer2", "transfer3", "transfer_with_literal"):
        categories["N6-MISC"]["TRANSFER"].append(entry)
    elif n.startswith("idim"):
        categories["N1-MATH"]["IDIM"].append(entry)
    elif n in ("sbut11", "msig", "sf"):
        categories["N6-MISC"]["特殊内建"].append(entry)

    # ── Cray Pointer ──
    elif n.startswith("cray_pointer") or n.startswith("cray_f90"):
        categories["X1-CRAY"]["Cray Pointer"].append(entry)
    elif n.startswith("pointer_"):
        if "target" in n: categories["X2-F90-PTR"]["F90 POINTER/TARGET"].append(entry)
        elif "with_double" in n: categories["X1-CRAY"]["Cray Pointer 双精度"].append(entry)
        else: categories["X2-F90-PTR"]["F90 指针其他"].append(entry)
    elif n.startswith("f90_pointer"):
        categories["X2-F90-PTR"]["F90 POINTER 操作"].append(entry)
    elif n.startswith("passing_cray"):
        categories["X1-CRAY"]["Cray Pointer 传参"].append(entry)
    elif n.startswith("point_chage"):
        categories["X1-CRAY"]["Cray Pointer 修改"].append(entry)
    elif n.startswith("pointee"):
        categories["X1-CRAY"]["Pointee 边缘"].append(entry)

    # ── Hollerith / BOZ / Hex ──
    elif n.startswith("hollerith"):
        categories["X3-HOLLERITH"]["Hollerith"].append(entry)
    elif n.startswith("real_hollerith"):
        categories["X3-HOLLERITH"]["REAL Hollerith"].append(entry)
    elif n.startswith("hexadecimal"):
        categories["X3-HOLLERITH"]["十六进制"].append(entry)
    elif n.startswith("boz"):
        categories["X3-HOLLERITH"]["BOZ"].append(entry)
    elif n.startswith("invalidOctal"):
        categories["X3-HOLLERITH"]["无效八进制"].append(entry)

    # ── Argument mismatch ──
    elif n.startswith("arg_mismatch"):
        categories["X4-ARG-MISMATCH"]["实参/形参不匹配"].append(entry)
    elif n.startswith("param_mismatch"):
        categories["X4-ARG-MISMATCH"]["参数数量不匹配"].append(entry)
    elif n.startswith("mismatch_args"):
        categories["X4-ARG-MISMATCH"]["参数不匹配 其他"].append(entry)
    elif n.startswith("lack_para"):
        categories["X4-ARG-MISMATCH"]["缺少参数"].append(entry)

    # ── Dynamic parameters ──
    elif n.startswith("dynamic_parameters"):
        categories["X5-DYNPARAM"]["动态参数"].append(entry)

    # ── F90 module ──
    elif n.startswith("module"):
        if "access" in n: categories["M1-MODULE"]["MODULE PRIVATE/PUBLIC"].append(entry)
        elif "contains" in n: categories["M1-MODULE"]["MODULE+CONTAINS"].append(entry)
        elif "simple" in n: categories["M1-MODULE"]["MODULE 基本"].append(entry)
        elif "use_only" in n: categories["M1-MODULE"]["USE ONLY"].append(entry)
        elif "use_rename" in n: categories["M1-MODULE"]["USE 重命名"].append(entry)
        else: categories["M1-MODULE"]["MODULE 其他"].append(entry)
    elif n.startswith("use_module"):
        categories["M1-MODULE"]["USE"].append(entry)
    elif n.startswith("f90_module"):
        categories["M1-MODULE"]["F90 多模块"].append(entry)

    # ── F90 derived type ──
    elif n.startswith("derived_type"):
        if "default" in n: categories["M2-DERIVED"]["派生类型 默认初始化"].append(entry)
        elif "nested" in n: categories["M2-DERIVED"]["派生类型 嵌套"].append(entry)
        else: categories["M2-DERIVED"]["派生类型 基本"].append(entry)
    elif n.startswith("sequence_type"):
        categories["M2-DERIVED"]["SEQUENCE TYPE"].append(entry)
    elif n.startswith("structure_record"):
        categories["M2-DERIVED"]["STRUCTURE/RECORD"].append(entry)
    elif n.startswith("f90_struct"):
        categories["M2-DERIVED"]["F90 STRUCT"].append(entry)

    # ── F90 other ──
    elif n.startswith("f90_assign"):
        if "array" in n: categories["M3-F90-DECL"]["F90 数组声明初始化"].append(entry)
        elif "char" in n: categories["M3-F90-DECL"]["F90 字符声明初始化"].append(entry)
        else: categories["M3-F90-DECL"]["F90 声明初始化"].append(entry)
    elif n.startswith("f90_initialized"):
        categories["M3-F90-DECL"]["F90 初始化数据对象"].append(entry)
    elif n.startswith("f90_character"):
        categories["M3-F90-DECL"]["F90 CHARACTER"].append(entry)
    elif n.startswith("f90_multi_attribute"):
        categories["M3-F90-DECL"]["F90 多属性声明"].append(entry)
    elif n.startswith("f90_no_head"):
        categories["M4-F90-FORMAT"]["F90 自由格式"].append(entry)
    elif n.startswith("f90_line_breaker"):
        categories["M4-F90-FORMAT"]["F90 注释"].append(entry)
    elif n.startswith("f90_multi_line"):
        if "string" in n: categories["M4-F90-FORMAT"]["F90 多行字符串"].append(entry)
        else: categories["M4-F90-FORMAT"]["F90 多行续行"].append(entry)
    elif n.startswith("f90_semicolon"):
        categories["M4-F90-FORMAT"]["F90 分号"].append(entry)
    elif n.startswith("f90_seperate"):
        categories["M4-F90-FORMAT"]["F90 分隔行"].append(entry)
    elif n.startswith("f90_ne_token"):
        categories["M4-F90-FORMAT"]["F90 .NE. token"].append(entry)
    elif n.startswith("f90_open"):
        categories["M5-F90-IO"]["F90 OPEN"].append(entry)
    elif n.startswith("f90_func_contains"):
        categories["M6-F90-PROC"]["F90 函数含CONTAINS"].append(entry)
    elif n.startswith("internal_procedure"):
        categories["M6-F90-PROC"]["内部过程"].append(entry)
    elif n.startswith("contains_"):
        categories["M6-F90-PROC"]["CONTAINS"].append(entry)
    elif n.startswith("elemental"):
        categories["M6-F90-PROC"]["ELEMENTAL"].append(entry)
    elif n.startswith("pure_function"):
        categories["M6-F90-PROC"]["PURE"].append(entry)
    elif n.startswith("intent_attribute"):
        categories["M6-F90-PROC"]["INTENT"].append(entry)
    elif n.startswith("optional_arg"):
        categories["M6-F90-PROC"]["OPTIONAL"].append(entry)
    elif n.startswith("interface"):
        if "block" in n: categories["M6-F90-PROC"]["INTERFACE块"].append(entry)
        else: categories["M6-F90-PROC"]["INTERFACE"].append(entry)
    elif n.startswith("generic_interface"):
        categories["M6-F90-PROC"]["GENERIC"].append(entry)
    elif n.startswith("operator_overload"):
        categories["M6-F90-PROC"]["OPERATOR重载"].append(entry)
    elif n.startswith("overload"):
        categories["M6-F90-PROC"]["重载"].append(entry)
    elif n.startswith("volatile"):
        categories["M3-F90-DECL"]["VOLATILE"].append(entry)

    # ── Misc ──
    elif n.startswith("pass_"):
        if "character" in n: categories["Z1-MISC"]["传参 字符"].append(entry)
        elif "int_for_char" in n: categories["Z1-MISC"]["传参 整型→字符"].append(entry)
        elif "const" in n: categories["Z1-MISC"]["传参 常量"].append(entry)
        elif "strings" in n: categories["Z1-MISC"]["传参 字符串"].append(entry)
        else: categories["Z1-MISC"]["传参 其他"].append(entry)
    elif n.startswith("call_"):
        if "amin1" in n: categories["Z1-MISC"]["CALL AMIN1"].append(entry)
        elif "fortran_or" in n: categories["Z1-MISC"]["CALL Fortran或"].append(entry)
        elif "func_var" in n: categories["Z1-MISC"]["CALL 函数指针"].append(entry)
        elif "grids3" in n: categories["Z1-MISC"]["CALL 网格"].append(entry)
        elif "matmul" in n: categories["Z1-MISC"]["CALL MATMUL"].append(entry)
        elif "mod" in n: categories["Z1-MISC"]["CALL MOD"].append(entry)
        elif "no_var" in n: categories["Z1-MISC"]["CALL 无返回值函数"].append(entry)
        elif "wloop" in n: categories["Z1-MISC"]["CALL 循环"].append(entry)
        else: categories["Z1-MISC"]["CALL 其他"].append(entry)
    elif n.startswith("confusing_var"):
        categories["Z1-MISC"]["混淆变量名"].append(entry)
    elif n.startswith("identifier"):
        categories["Z1-MISC"]["标识符"].append(entry)
    elif n.startswith("combine_decl"):
        categories["Z1-MISC"]["合并声明"].append(entry)
    elif n.startswith("comments"):
        categories["Z1-MISC"]["注释"].append(entry)
    elif n.startswith("const_analysis"):
        categories["Z1-MISC"]["常量分析"].append(entry)
    elif n.startswith("dependency"):
        categories["Z1-MISC"]["依赖环"].append(entry)
    elif n.startswith("decl_before"):
        categories["Z1-MISC"]["声明位置"].append(entry)
    elif n.startswith("include"):
        if "test" in n: categories["Z1-MISC"]["INCLUDE 测试"].append(entry)
        else: categories["Z1-MISC"]["INCLUDE"].append(entry)
    elif n.startswith("init_example"):
        categories["Z1-MISC"]["初始化示例"].append(entry)
    elif n.startswith("long_lines"):
        categories["Z1-MISC"]["长行"].append(entry)
    elif n.startswith("seperate_line"):
        categories["Z1-MISC"]["分隔行"].append(entry)
    elif n.startswith("semicolon"):
        if "example" in n: categories["Z1-MISC"]["分号"].append(entry)
        else: categories["M4-F90-FORMAT"]["F90 分号"].append(entry)
    elif n.startswith("statement_function"):
        categories["Z1-MISC"]["语句函数"].append(entry)
    elif n.startswith("tab_syndrome"):
        categories["Z1-MISC"]["Tab综合征"].append(entry)
    elif n.startswith("unused_arg"):
        categories["Z1-MISC"]["未用参数"].append(entry)
    elif n.startswith("conv_recipe"):
        categories["Z1-MISC"]["转换配方"].append(entry)
    elif n.startswith("vector_diff"):
        categories["Z1-MISC"]["向量差"].append(entry)
    elif n.startswith("int_initialized"):
        categories["Z1-MISC"]["整型初始化"].append(entry)
    elif n.startswith("getfilein"):
        categories["Z1-MISC"]["文件输入"].append(entry)
    elif n.startswith("file_names"):
        pass  # not a test file
    elif n in ("RealFem", "SizeAndSize"):
        categories["Z1-MISC"]["特殊案例"].append(entry)
    elif n.startswith("multi_common"):
        pass  # directory, not a file

    # ── Catch remaining ──
    else:
        categories["Z2-UNCATEGORIZED"]["未分类"].append(entry)

# ── Generate markdown ──
lines = []
def w(s=""): lines.append(s)

w("# DeepF2C 测试驱动开发计划")
w()
w("> **基线**: 所有非黑名单测试。**黑名单**（`gfortrain`/`convert`/`build`/`diff`）不纳入开发。")
w("> **验证方式**: `python run.py` 全Phase PASS则勾选。**输出特性优先级最高**（PASS依赖输出对比）。")
w()
w("**状态标记**: ⊘ EXCLUDED（黑名单排除） | ⏳ BLOCKED（gfortran黑名单，待ifort验证） | `[ ]` 未通过 | `[x]` 已PASS")
w()
w("---")
w()
w("# Phase 1: 输出特性（最高优先级）")
w()
w("> 测试通过依赖 Fortran vs C++ stdout 对比，输出特性必须最先确保正确。")

# Phase ordering - output first
phase_order = [
    ("O1-PRINT", "1.1 PRINT 语句", "PRINT 列表定向/格式化输出"),
    ("O2-WRITE-FORMATTED", "1.2 WRITE 语句", "WRITE 所有形式"),
    ("O3-WRITE-IMPLIED-DO", "1.3 WRITE 隐含DO", "WRITE 中含隐含DO循环"),
    ("O4-WRITE-INTERNAL", "1.4 内部WRITE", "WRITE 到字符变量"),
    ("O5-FORMAT", "1.5 FORMAT 语句", "FORMAT 所有说明符"),
]

for key, title, desc in phase_order:
    if key not in categories or not categories[key]:
        continue
    w(f"### {title}")
    w()
    for feat, items in sorted(categories[key].items()):
        w(f"#### {feat}")
        w()
        for it in items:
            # Determine if this is a validatable test
            name = it.split("`")[1].replace("test/", "").replace(".f", "").replace(".f90", "")
            if is_valid(name):
                w(f"- [ ] {it}")
            else:
                w(f"- [ ] {it}")
        w()
    w()

w("---")
w()
w("# Phase 2: 输入特性")
w()

for key, title in [("I1-READ", "2.1 READ 语句")]:
    if key not in categories: continue
    w(f"### {title}")
    w()
    for feat, items in sorted(categories[key].items()):
        w(f"#### {feat}")
        w()
        for it in items:
            name = it.split("`")[1].replace("test/", "").replace(".f", "").replace(".f90", "")
            w(f"- [ ] {it}")
        w()
    w()

w("---")
w()
w("# Phase 3: I/O 文件操作")
w()

if "I2-FILE-OPS" in categories:
    w("### 3.1 文件操作")
    w()
    for feat, items in sorted(categories["I2-FILE-OPS"].items()):
        w(f"#### {feat}")
        w()
        for it in items:
            name = it.split("`")[1].replace("test/", "").replace(".f", "").replace(".f90", "")
            w(f"- [ ] {it}")
        w()
    w()

w("---")
w()
w("# Phase 4: 程序单元")
w()

for key, title in [
    ("P1-PROGRAM", "4.1 PROGRAM"),
    ("P2-SUBROUTINE", "4.2 SUBROUTINE"),
    ("P3-FUNCTION", "4.3 FUNCTION"),
    ("P4-BLOCKDATA", "4.4 BLOCK DATA"),
    ("P5-ENTRY", "4.5 ENTRY"),
    ("P6-EXTERNAL", "4.6 EXTERNAL"),
    ("P7-INTRINSIC", "4.7 INTRINSIC"),
]:
    if key not in categories: continue
    w(f"### {title}")
    w()
    for feat, items in sorted(categories[key].items()):
        w(f"#### {feat}")
        w()
        for it in items:
            name = it.split("`")[1].replace("test/", "").replace(".f", "").replace(".f90", "")
            w(f"- [ ] {it}")
        w()
    w()

w("---")
w()
w("# Phase 5: 数据类型与声明")
w()

for key, title in [
    ("D1-INTEGER", "5.1 INTEGER"),
    ("D2-REAL", "5.2 REAL"),
    ("D3-DOUBLE", "5.3 DOUBLE PRECISION"),
    ("D4-COMPLEX", "5.4 COMPLEX"),
    ("D5-LOGICAL", "5.5 LOGICAL"),
    ("D6-CHARACTER", "5.6 CHARACTER"),
    ("D7-IMPLICIT", "5.7 IMPLICIT"),
    ("D8-PARAMETER", "5.8 PARAMETER"),
    ("D9-DIMENSION", "5.9 DIMENSION"),
    ("D10-TYPE-DECL", "5.10 类型声明"),
    ("D11-KIND", "5.11 KIND"),
]:
    if key not in categories: continue
    w(f"### {title}")
    w()
    for feat, items in sorted(categories[key].items()):
        w(f"#### {feat}")
        w()
        for it in items:
            name = it.split("`")[1].replace("test/", "").replace(".f", "").replace(".f90", "")
            w(f"- [ ] {it}")
        w()
    w()

w("---")
w()
w("# Phase 6: 存储与内存")
w()

for key, title in [
    ("S1-COMMON", "6.1 COMMON"),
    ("S2-EQUIVALENCE", "6.2 EQUIVALENCE"),
    ("S3-SAVE", "6.3 SAVE"),
    ("S4-DATA", "6.4 DATA"),
]:
    if key not in categories: continue
    w(f"### {title}")
    w()
    for feat, items in sorted(categories[key].items()):
        w(f"#### {feat}")
        w()
        for it in items:
            name = it.split("`")[1].replace("test/", "").replace(".f", "").replace(".f90", "")
            w(f"- [ ] {it}")
        w()
    w()

w("---")
w()
w("# Phase 7: 控制流")
w()

for key, title in [
    ("C1-CONTROL", "7.1 GOTO / ASSIGN"),
    ("C2-IF", "7.2 IF"),
    ("C3-DO", "7.3 DO 循环"),
    ("C4-STOP", "7.4 STOP / PAUSE"),
    ("C5-SELECT", "7.5 SELECT CASE"),
    ("C6-ALT-RETURN", "7.6 交替返回"),
    ("C7-SCOPE", "7.7 作用域"),
    ("C8-RECURSIVE", "7.8 递归"),
]:
    if key not in categories: continue
    w(f"### {title}")
    w()
    for feat, items in sorted(categories[key].items()):
        w(f"#### {feat}")
        w()
        for it in items:
            name = it.split("`")[1].replace("test/", "").replace(".f", "").replace(".f90", "")
            w(f"- [ ] {it}")
        w()
    w()

w("---")
w()
w("# Phase 8: 数组操作")
w()

for key, title in [
    ("A1-ARRAY", "8.1 F77 数组"),
    ("A2-ARRAY-F90", "8.2 F90 数组增强"),
]:
    if key not in categories: continue
    w(f"### {title}")
    w()
    for feat, items in sorted(categories[key].items()):
        w(f"#### {feat}")
        w()
        for it in items:
            name = it.split("`")[1].replace("test/", "").replace(".f", "").replace(".f90", "")
            w(f"- [ ] {it}")
        w()
    w()

w("---")
w()
w("# Phase 9: 表达式与运算符")
w()

for key, title in [
    ("E1-EXPR", "9.1 算术表达式"),
    ("E2-LOGICAL-OPS", "9.2 逻辑运算"),
    ("E3-REL-OPS", "9.3 关系运算"),
    ("E4-POWER", "9.4 幂运算"),
]:
    if key not in categories: continue
    w(f"### {title}")
    w()
    for feat, items in sorted(categories[key].items()):
        w(f"#### {feat}")
        w()
        for it in items:
            name = it.split("`")[1].replace("test/", "").replace(".f", "").replace(".f90", "")
            w(f"- [ ] {it}")
        w()
    w()

w("---")
w()
w("# Phase 10: 内建函数")
w()

for key, title in [
    ("N1-MATH", "10.1 数学内建"),
    ("N2-TRIG", "10.2 三角函数"),
    ("N3-STRING", "10.3 字符串内建"),
    ("N4-BIT", "10.4 位操作内建"),
    ("N5-CONVERT", "10.5 类型转换内建"),
    ("N6-MISC", "10.6 杂项内建"),
]:
    if key not in categories: continue
    w(f"### {title}")
    w()
    for feat, items in sorted(categories[key].items()):
        w(f"#### {feat}")
        w()
        for it in items:
            name = it.split("`")[1].replace("test/", "").replace(".f", "").replace(".f90", "")
            w(f"- [ ] {it}")
        w()
    w()

w("---")
w()
w("# Phase 11: 特殊语法与非标准扩展")
w()

for key, title in [
    ("X1-CRAY", "11.1 Cray Pointer"),
    ("X2-F90-PTR", "11.2 F90 指针"),
    ("X3-HOLLERITH", "11.3 Hollerith / 十六进制 / BOZ"),
    ("X4-ARG-MISMATCH", "11.4 实参/形参不匹配"),
    ("X5-DYNPARAM", "11.5 动态参数"),
]:
    if key not in categories: continue
    w(f"### {title}")
    w()
    for feat, items in sorted(categories[key].items()):
        w(f"#### {feat}")
        w()
        for it in items:
            name = it.split("`")[1].replace("test/", "").replace(".f", "").replace(".f90", "")
            w(f"- [ ] {it}")
        w()
    w()

w("---")
w()
w("# Phase 12: F90 模块系统")
w()

for key, title in [
    ("M1-MODULE", "12.1 MODULE / USE"),
    ("M2-DERIVED", "12.2 派生类型"),
    ("M3-F90-DECL", "12.3 F90 声明增强"),
    ("M4-F90-FORMAT", "12.4 F90 自由格式"),
    ("M5-F90-IO", "12.5 F90 I/O 增强"),
    ("M6-F90-PROC", "12.6 F90 过程增强"),
]:
    if key not in categories: continue
    w(f"### {title}")
    w()
    for feat, items in sorted(categories[key].items()):
        w(f"#### {feat}")
        w()
        for it in items:
            name = it.split("`")[1].replace("test/", "").replace(".f", "").replace(".f90", "")
            w(f"- [ ] {it}")
        w()
    w()

w("---")
w()
w("# Phase 13: 杂项")
w()

for key, title in [
    ("Z1-MISC", "13.1 杂项测试"),
    ("Z2-UNCATEGORIZED", "13.2 未分类"),
]:
    if key not in categories or not categories[key]:
        continue
    w(f"### {title}")
    w()
    for feat, items in sorted(categories[key].items()):
        w(f"#### {feat}")
        w()
        for it in items:
            name = it.split("`")[1].replace("test/", "").replace(".f", "").replace(".f90", "")
            w(f"- [ ] {it}")
        w()
    w()

w("---")
w()
w("# 附录：黑名单排除项（不纳入开发）")
w()
w("## gfortran 黑名单（ifort专有语法，gfortran不支持）")
w()
for name in sorted(gfortran_bl):
    w(f"- ⊘ `test/{name}.f`" if (TEST / f"{name}.f").exists() else f"- ⊘ `test/{name}.f90`")
w()
w("## diff 黑名单（交互式I/O等基本设定差异）")
w()
for name in sorted(diff_bl):
    w(f"- ⊘ `test/{name}.f`" if (TEST / f"{name}.f").exists() else f"- ⊘ `test/{name}.f90`")
w()
w("## convert 黑名单")
w()
for name in sorted(convert_bl):
    w(f"- ⊘ `test/{name}.f`" if (TEST / f"{name}.f").exists() else f"- ⊘ `test/{name}.f90`")
w()
w("## build 黑名单")
w()
for name in sorted(build_bl):
    w(f"- ⊘ `test/{name}.f`" if (TEST / f"{name}.f").exists() else f"- ⊘ `test/{name}.f90`")

# Write
output_path = ROOT / "PROGRESS.md"
with open(output_path, "w", encoding="utf-8") as f:
    f.write("\n".join(lines))

print(f"Written {output_path} ({len(lines)} lines)")

# Stats
total_feats = sum(len(v) for v in categories.values())
total_items = sum(len(items) for v in categories.values() for items in v.values())
valid_items = 0
for v in categories.values():
    for items in v.values():
        for it in items:
            name = it.split("`")[1].replace("test/", "").replace(".f", "").replace(".f90", "")
            if is_valid(name): valid_items += 1

print(f"Features: {total_feats}, Test mappings: {total_items}, Validatable: {valid_items}")
