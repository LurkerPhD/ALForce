# fix: f90_array — F90 array constructor `[...]` in fixed-format with line continuation

## 问题描述

`test/f90_array.f` 使用 F90 数组构造函数语法 `[...]`（而非 F77 的 `(/.../)`），并配合固定格式的行继续标记 `+`：

```fortran
      program main
        integer a(3), b(9)
        a = [1,2,3]
        print*,"a=", a
        b = [ 1, 2, 3,
     +  4,5,6,
     +  7,8,9
     +  ]
        print*,"b=",b
        end
```

预期输出：
```
a=                     1                     2                     3
 b=                     1                     2                     3
                     4                     5                     6
                     7                     8                     9
```

### 错误原因

该案例在初始版本中即已通过，无需修复。支持原理：

1. **数组构造函数语法**：解析器已支持 `[...]` 作为数组构造函数，生成 `Assignment` 节点，左侧为数组变量，右侧为 `ArrayConstructor` 节点。
2. **代码生成**：`CodeGenerator` 将 `ArrayConstructor` 转换为临时数组 + `std::copy` 的模式，与数组赋值语义一致。
3. **固格式行继续**：第 6-7 行以 `+` 开头作为继续行，预处理阶段已正确处理。
4. **数组打印**：通过 `f2c::ido` 迭代器按列主序打印数组元素。

## 变更文件

无代码变更 — 该案例在现有 pipeline 下直接通过。

## 测试结果

```bash
$ python3 run.py --fc ifort --int8 --real8 --clean f90_array
...
PASS f90_array
```
