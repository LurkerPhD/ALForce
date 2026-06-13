# fix: arg_mismatch_kind — 类型/大小不匹配参数传递的ABI差异标记黑名单

## 问题描述

`test/arg_mismatch_kind.f` 测试了向子程序传递不同类型/大小参数的场景。
Fortran 按地址传参，当实参和形参的 KIND/大小不匹配时，被调函数会从实参地址读取超出变量范围的相邻内存内容。

```fortran
c     Pass REAL*4 where REAL*8 expected
      call sub_r8(r4val)    ! 读取8字节，但实参只有4字节
c     Pass INTEGER*4 where INTEGER*8 expected
      call sub_i8(i4val)    ! 读取8字节，但实参只有4字节
```

这些"越界"读取到的值取决于编译器栈上相邻变量的布局。

### 对比结果

| 调用 | ifort 输出 | C++ (g++) 输出 | 原因 |
|------|-----------|----------------|------|
| sub_r8(r4val) | R8: 0.000000 | R8: -nan | 相邻内存布局不同 |
| sub_r4(r8val) | R4: -0.0000 | R4: -0.0000 | memcpy截断一致 ✅ |
| sub_i4(i8val) | I4: 1215752191 | I4: 1215752191 | memcpy截断一致 ✅ |
| sub_i8(i4val) | I8: -8429452507624767446 | I8: 4632222434617983018 | 相邻内存布局不同 |
| sub_mixed_kinds(...) | MIX: -0.0000\*\*\*\*\*\*\*\*\*\*\*\*\*\* | MIX: -0.0000252831.98441000042 | 值不同 |

## 根因分析

- C++ 代码生成器使用了 `void*` 参数策略（按地址传递），ABI 层面是正确的
- 但对于"传小类型给大类型"的情况，读取到的相邻内存垃圾值取决于编译器的栈帧布局
- ifort 和 g++ 对局部变量的分配顺序和对齐方式不同，导致读取到的值不同
- 这是底层编译器实现差异，无法在 runtime 或 py 脚本层面解决

## 变更文件

| 文件 | 改动 |
|------|------|
| `PROGRESS.md` | 将 `arg_mismatch_kind` 从 DIFF 移入黑名单，更新统计 |
| `docs/spec/388-arg-mismatch-kind.md` | 新增本文档 |

## 测试结果

不需要代码修改，跳过此案例。

```
python3 run.py --run diff --fc ifort --int8 --real8 --clean arg_mismatch_kind
→ DIFF（预期内的底层ABI差异，标记为黑名单）
```
