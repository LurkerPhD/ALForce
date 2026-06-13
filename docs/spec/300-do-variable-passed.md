# fix: do_variable_passed — DO loop variable passed as subroutine argument

## 问题描述

`test/do_variable_passed.f` 测试 DO 循环变量作为子程序参数传入时，循环结束后该变量的值是否与 Fortran 语义一致。

```fortran
      subroutine sub(iarg)
      do iarg=1,2
        write(6, *) iarg+13
      enddo
      end

      program prog
      call sub(num)
      write(6, *) num+17
      end
```

Fortran 中 DO 循环结束后，循环变量的值为**退出判断失败时的增量值**。对于 `do iarg=1,2`：
- iarg=1 → 输出 14
- iarg=2 → 输出 15
- 循环结束后 iarg 递增为 3（超出上界）
- 返回主程序后 num=3 → 输出 20

预期输出：
```
14
15
20
```

## 修改方案

该案例无需修改代码即可通过。生成的 C++ 代码中，`for (iarg = 1; iarg <= 2; iarg += 1)` 循环在结束后 `iarg` 值为 3，与 Fortran DO 循环的后期语义一致。由于参数通过 `void*` 指针传递，DO 循环直接修改调用方的变量，正确传播了循环后的终值。

生成的 C++ 代码：
```cpp
void F2C_ABI_PROC(sub)(void* _p_iarg) {
    f2c_integer& iarg = *static_cast<f2c_integer*>(_p_iarg);
    for (iarg = 1; iarg <= 2; iarg += 1) {
        f2c::write(6), (iarg + 13);
    }
}

int main(int argc, char** argv) {
    f2c_integer num = {0};
    F2C_ABI_PROC(sub)(&num);
    f2c::write(6), (num + 17);
    return 0;
}
```

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| (无) | 无需修改代码，现有 pipeline 已正确处理 |

## 测试结果

```
python3 run.py do_variable_passed --int8 --real8 --clean
  ...
  [1/1] PASS do_variable_passed
  ...
  Overall PASS
```
