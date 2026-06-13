# fix: data-equivalence-common — Handle DATA initialization of EQUIVALENCE aliases of COMMON variables

## 问题描述

当 EQUIVALENCE 语句将局部变量与 COMMON 变量别名，并且 DATA 语句初始化该局部别名变量时，生成的 C++ 代码中该 DATA 初始化被完全忽略，导致输出全为零。

测试用例 `test/equivalence_data.f`:

```fortran
      program prog
      common /scr/ nums(2), numx
      dimension numse(3)
      equivalence(nums, numse)
      data numse / 12, 34, 56 /
      write(6, *) numse
      write(6, *) numx, nums
      end
```

在 Fortran 中：
- COMMON 块 `/scr/` 包含 `nums(2)` 和 `numx`
- `numse(3)` 通过 EQUIVALENCE 与 `nums` 共享起始地址
- `data numse / 12, 34, 56 /` 初始化 numse 的三个元素
- numse(3) 的存储位置与 numx 重叠，因此 numx 也被初始化为 56

预期输出：
```
          12          34          56
          56          12          34
```

生成的 C++ 输出（修复前）：
```
           0           0           0
           0           0           0
```

## 修改方案

在 `deepf2c/codegen/generator.py` 中：

1. **`CppGenerator.generate()` 文件作用域检测扩展**：`_has_common_data` 检测逻辑新增对 EQUIVALENCE 别名的检查。如果某个 DATA 语句的目标变量是 COMMON 变量的 EQUIVALENCE 别名，则同样触发 `_f2c_comdata_init` 标志的声明，确保子例程/函数中的 DATA 初始化被一次性保护。

2. **Program 单元发射新增**：在 `_emit_equivalence_refs()` 之后（EQUIVALENCE 别名变量已声明），检查文件级 `_file_data_map` 中是否有以 EQUIVALENCE 别名命名的 DATA 条目。若有，则通过别名指针直接写入 DATA 值。

3. **Subroutine 和 Function 单元发射新增**：相同的逻辑同样应用于子例程和函数，并包裹在 `_f2c_comdata_init` 一次性保护中。

### 关键代码变更

在 `_collect_common_data_vars` 等效的文件作用域检查中，增加 EQUIVALENCE 别名扫描：

```python
# Also collect all EQUIVALENCE aliases of COMMON variables
_common_equiv_aliases = set()
for _unit in units:
    _body = _unit.get("body", [])
    _eq_map = self._collect_equivalence_info(_body, _common_vars)
    for _aname, (_bname, _bindices, _aindices) in _eq_map.items():
        if _bname in _common_vars:
            _common_equiv_aliases.add(_aname)
```

在 Program 的 DATA 发射后、EQUIVALENCE 引用后增加：

```python
# Emit DATA initialization for EQUIVALENCE aliases of COMMON variables
if equiv_map and _file_data_map_equiv and common_names:
    for _aname, (_bname, _bindices, _aindices) in equiv_map.items():
        if _bname in common_names and _aname in _file_data_map_equiv:
            _vals = _file_data_map_equiv[_aname]
            if _vals:
                for _j, _val in enumerate(_vals):
                    self._emit(f"{_safe_aname}[{_j}] = ...;")
```

子例程/函数版本类似，但包裹在 `if (!_f2c_comdata_init)` 保护中。

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/codegen/generator.py` | 文件作用域 `_has_common_data` 检测增加 EQUIVALENCE 别名扫描；Program/Subroutine/Function 发射分别增加 EQUIVALENCE 别名的 DATA 初始化代码 |

## 测试结果

```bash
# ifort
$ python3 run.py --int8 --real8 --clean equivalence_data
DeepF2C Test Runner
Tests: 1
Pipeline: run_pipeline.py  |  FC: ifort  |  CC: g++
Mode: diff

Phase 1: Convert Fortran → C++ (1 tests)
    [1/1] equivalence_data ... ✓
  1 converted  (total: 1)

Phase 2: CMake configure ...
  ✓ Configure done

Phase 3: Build C++ executables (1 tests)
    [1/1] f2c_equivalence_data_cpp ... ✓
  1 built  (total: 1)

Phase 4: Run & compare (1 tests)
    [1/1] PASS equivalence_data

# gfortran
$ python3 run.py --fc gfortran --int8 --real8 --clean equivalence_data
...
    [1/1] PASS equivalence_data
```

回归测试（ifort）：COMMON + EQUIVALENCE 相关的已 PASS 用例（7 个）全部保持 PASS。
