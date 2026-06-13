# fix: calling_conversion_check — Cross-file external function call resolution

## 问题描述

`test/calling_conversion_check/` 是一个多文件测试（`main.f` + `func.f`），验证外部函数调用的跨文件转换。

```fortran
! func.f
      CHARACTER *4 function chrx()
      chrx = "ABCD" 
      end

      integer function chrxi()
      chrxi = 3
      end
```

```fortran
! main.f
      program main 
      integer chrxi
      CHARACTER *4   CHRX

      print*, chrxi(), chrx()

      end
```

预期输出：`3 ABCD`

该测试被加入 `run_blacklist.json`。经分析，转换后 C++ 存在以下问题：
1. **跨文件函数返回类型不可见** — `codegen/generator.py` 中 `_func_ret_types` 字典在每个源文件生成时被重置（`self._func_ret_types = {}`），导致 `main.f` 无法获取定义在 `func.f` 中的 `chrxi` 和 `chrx` 的返回类型
2. **函数被当作子例程生成** — 由于返回类型未知，`_print_items_str` 将 `chrxi()` 和 `chrx()` 当作 CALL 语句生成，创建 `f2c_real` 临时变量并通过 `void*` 调用，类型完全错误
3. **CHARACTER\*N 包装函数被跳过** — 头文件生成时，`_generate_header` 中 `CHARACTER*(*)` 的跳过条件误将 `CHARACTER*4`（定长）也跳过，导致 `func.h` 缺少 `CHRX()` 的 C++ 便利包装
4. **缺少跨文件头文件包含** — `main.h` 未包含 `func.h`，生成后无法编译

```cpp
// 原来的错误生成代码
f2c_real _f2c_ret_1 = {0};       // ← 类型错误，应为 f2c_integer
f2c_real _f2c_ret_2 = {0};       // ← 类型错误，应为 f2c::fstring<4>
CHRXI(&_f2c_ret_1, );            // ← 调用约定错误，chrxi 返回标量值
CHRX(&_f2c_ret_2, );             // ← CHRX 包装函数不存在
f2c::write(6), _f2c_ret_1, _f2c_ret_2;
```

## 修改方案

1. **全局 `_func_ret_types` 预扫描** — 在 `generate()` 方法的逐文件生成循环之前，增加一次全局预扫描（Phase 0.5），收集所有文件中 Function 单元的返回类型到 `self._global_func_ret_types`。逐文件循环中从全局字典拷贝初始化 `self._func_ret_types`，确保跨文件函数返回类型可见
2. **函数定义到文件的映射** — 同步收集 `self._func_def_file`（函数名 → 文件 ID）和 `self._file_id_to_header`（文件 ID → 头文件名），用于跨文件依赖分析
3. **跨文件头文件包含** — 新增 `_collect_cross_file_refs` 递归扫描函数，收集当前文件中引用但定义在其他文件的函数，在生成的 head 中添加对应 `#include "other.h"`。新增 `external_headers` 参数传递到 `_generate_header`
4. **CHARACTER\*N 包装条件修正** — 将 `_generate_header` 中 CHARACTER 包装函数的跳过条件从 `"*" in fret` 改为 `"*(*)" in fret`，只跳过 CHARACTER*(*)（不定长），保留 CHARACTER*N（定长）的便利包装

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/codegen/generator.py` | 新增 Phase 0.5 全局预扫描；新增 `_collect_cross_file_refs` 辅助函数；修正 `_func_ret_types` 初始化；增加跨文件 include；修正 CHARACTER\*N 包装条件 |
| `docs/spec/359-cross-file-function-calls.md` | 新增：本说明文档 |
| `PROGRESS.md` | calling_conversion_check 从 ⊘ 黑名单移至 ✅ 已完成；更新统计表 |

## 测试结果

```
python3 run.py calling_conversion_check --fc ifort --int8 --real8 --clean
```

生成的 C++ 代码正确：

```cpp
// func.h
extern "C" {
void F2C_ABI_PROC(chrx)(void* _result, size_t _result_len);
f2c_integer F2C_ABI_PROC(chrxi)();
}
inline f2c::fstring<4> CHRX() {
    f2c::fstring<4> _result;
    F2C_ABI_PROC(chrx)(&_result, 4);
    return _result;
}
inline f2c_integer CHRXI() {
    return F2C_ABI_PROC(chrxi)();
}

// main.cpp (with #include "func.h" from main.h)
f2c::fstring<4> _f2c_ret_1 = {};
F2C_ABI_PROC(chrx)(&_f2c_ret_1, sizeof(_f2c_ret_1));
f2c::write(6), F2C_ABI_PROC(chrxi)(), _f2c_ret_1;

// Output: 3 ABCD  ✓ matches Fortran
```

C++ 输出 `3 ABCD` 与 gfortran 输出一致。需要手动从 `run_blacklist.json` 中移除 `calling_conversion_check`。
