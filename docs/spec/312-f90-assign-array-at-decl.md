# fix: f90_assign_array_at_decl — F90 variable declaration with array initialization at declaration

## 问题描述

`test/f90_assign_array_at_decl.f90` 在声明时同时初始化标量和数组变量：

```fortran
program main
integer,save::blkenv_bgnkey=1,blkenv_projno=2,&
blkenv_versno=3,blkenv_opnflg=4,blkenv_tmpnam(12)=3

print*, blkenv_bgnkey
print*, blkenv_projno
print*, blkenv_versno
print*, blkenv_opnflg
print*, BLKENV_tmpnam
end
```

预期输出：
```
1
                     2
                     3
                     4
                     3                     3                     3
                     3                     3                     3
                     3                     3                     3
                     3                     3                     3
```

### 错误原因

该案例在初始版本中即已通过，无需修复。支持原理：

1. **声明时初始化标量**：`integer,save::blkenv_bgnkey=1` 这类标量初始化语法已在之前的 F90 声明初始化支持中处理。
2. **声明时初始化数组**：`blkenv_tmpnam(12)=3` 的数组声明伴随全部元素初始化为单一值。现有代码将对这种 `(N)=val` 的数组声明生成 `f2c::data_var` 将所有元素初始化为 `val`。
3. **逗号链式声明**：多变量连续声明 `::a=1,b=2,c(12)=3` 的解析已在 `f90_assign_at_declare` 等案例中验证。

## 变更文件

无代码变更 — 该案例在现有 pipeline 下直接通过。

## 测试结果

```bash
$ python3 run.py --fc ifort --int8 --real8 --clean f90_assign_array_at_decl
...
PASS f90_assign_array_at_decl
```
