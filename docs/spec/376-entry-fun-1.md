# fix: entry_fun_1 — ENTRY function with SAVE variables (existing pipeline support)

## 问题描述

`test/entry_fun_1.f` 包含一个整型函数 `ifuni` 及其 ENTRY 点 `ifunc`，使用 `SAVE` 保持变量跨调用状态：

```fortran
      integer function ifuni
      save num, num2
      num = 1
      num2 = -40
      ifuni = num + num2
      return
      entry ifunc
      num = num + num
      num2 = num2 + 20
      ifunc = num + num2
      end

      program prog
      write(6, *) ifuni()
      write(6, *) ifunc()
      write(6, *) ifunc()
      write(6, *) ifuni()
      write(6, *) ifunc()
      write(6, *) ifunc()
      end
```

预期输出：
```
 -39
 -18
 4
 -39
 -18
 4
```

`entry_fun_1` 在 gfortran 黑名单中——gfortran 无法编译原始 Fortran 源码（`ENTRY` 在 `FUNCTION` 内导致的解析歧义），但 ifort 编译通过。

## 修改方案

无需代码修改。生成的 C++ 代码已正确处理 ENTRY 模式和 SAVE 变量：
- `ifuni_()` 函数：执行 `num=1; num2=-40` 初始化后返回 `num+num2`
- `ifunc_()` 函数：从 ENTRY 点开始执行，跳过初始化，直接 `num=num+num; num2=num2+20`
- SAVE 变量 `num`、`num2` 提升为文件作用域的 `static` 变量，跨调用保持状态

生成的关键 C++ 代码结构：
```cpp
static f2c_integer _f2c_save_ifuni_num = {0};
static f2c_integer _f2c_save_ifuni_num2 = {0};

extern "C" f2c_integer ifuni_() {
    auto& num = _f2c_save_ifuni_num;
    auto& num2 = _f2c_save_ifuni_num2;
    num = 1;
    num2 = (-40);
    return (num + num2);
}

extern "C" f2c_integer ifunc_() {
    auto& num = _f2c_save_ifuni_num;
    auto& num2 = _f2c_save_ifuni_num2;
    num = (num + num);
    num2 = (num2 + 20);
    return (num + num2);
}
```

## 变更文件

无。该案例已被现有 pipeline 正确处理，无需修改 runtime 头文件或 Python 脚本。

## 测试结果

```
$ python3 run.py --fc ifort --int8 --real8 --clean entry_fun_1
Phase 1: Convert Fortran → C++ (1 tests)
    [1/1] entry_fun_1 ... ✓
Phase 2: CMake configure ... ✓
Phase 3: Build C++ executables (1 tests)
    [1/1] f2c_entry_fun_1_cpp ... ✓
Phase 4: Run & compare (1 tests)
    [1/1] PASS entry_fun_1
```

ifort PASS，gfortran 因编译器限制无法编译原始 Fortran 源码，测试保留在 gfortran 黑名单中。
