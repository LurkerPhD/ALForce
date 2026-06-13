# read_star_integer: 交互式 I/O 跳过处理

## 问题描述

测试用例 `test/read_star_integer.f` 从标准输入读取整数，然后输出 `num+1`。

```fortran
program prog
read(5, *) num
write(6, *) num+1
end
```

该用例包含 `read(5, *)`（从 stdin 读取），属于交互式 I/O。生成的 C++ 程序无法在非交互式测试环境中提供标准输入数据，因此无法自动验证输出。

## 处理方式

标记为 **SKIP**，归入黑名单。根据项目规范，交互式 I/O 案例不纳入自动测试。

## 修改内容

| 文件 | 变更 |
|------|------|
| `PROGRESS.md` | 将 `read_star_integer` 从 `[ ]` 改为 `[x]`，添加说明「从标准输入 READ(5, *)，交互式 I/O 跳过」 |

## 状态

- ⊘ `read_star_integer` — SKIP（交互式 I/O，无法自动测试）
