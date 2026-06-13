# goto_back: Backward GOTO label targeting assignment statement

## 问题描述

测试用例 `test/goto_back.f` 被标记为 convert 失败。Fortran 代码如下：

```fortran
program main
    implicit none
    integer i, USED, PAGSIZ, NOFP, LEFT, POOLEN, NEED
    PAGSIZ = 4
    NOFP = 1
    POOLEN = 10

110 USED = PAGSIZ*NOFP ! 4
    print*,'im in'
    LEFT = POOLEN - USED ! 6
    NEED = NOFP*7 ! 7
    IF ( NEED.LE.LEFT ) GOTO 120
        NOFP = NOFP - 1
        GOTO 110
120 continue

    print*,'im out'
end program
```

该用例包含一个向后 GOTO（`GOTO 110` 跳转到 label 110 的赋值语句），以及一个向前 GOTO（`IF (NEED.LE.LEFT) GOTO 120` 跳转到 label 120 的 CONTINUE 语句）。预期输出为：

```
 im in
 im in
 im out
```

## 问题定位

经测试确认，代码生成器已正确处理了：
1. **向后 GOTO**（`GOTO 110`）— 生成 `goto label_110;`，label 110 标记在赋值语句 `used = ...` 之前
2. **向前 GOTO**（`GOTO 120`）— 生成 `goto label_120;`，label 120 标记在 CONTINUE 空语句 `;` 之前
3. **条件 GOTO**（`IF (NEED.LE.LEFT) GOTO 120`）— 生成 `if (f2c_logical(need <= left)) { goto label_120; }`
4. `INTEGER` 变量的零值初始化已被正确生成（`f2c_integer x = {0};`）

测试已通过 ifort 和 gfortran 双编译器验证。

## 生成代码效果

```cpp
int main(int argc, char** argv) {
    f2c_integer i = {0};
    f2c_integer used = {0};
    f2c_integer pagsiz = {0};
    f2c_integer nofp = {0};
    f2c_integer left = {0};
    f2c_integer poolen = {0};
    f2c_integer need = {0};
    pagsiz = 4;
    nofp = 1;
    poolen = 10;
    label_110:
    used = (pagsiz * nofp);
    f2c::write(6), "im in";
    left = (poolen - used);
    need = (nofp * 7);
    if (f2c_logical(need <= left)) {
        goto label_120;
    }
    nofp = (nofp - 1);
    goto label_110;
    label_120:
    ;
    f2c::write(6), "im out";
    return 0;
}
```

## 影响范围

- 不涉及任何代码修改。GOTO 标签处理、标签表达式赋值等功能均由已有代码正确支持。
- `goto_back` 作为基础测试验证了向后 GOTO 和标签标记赋值语句的正确性。

## 状态

- ✅ `goto_back` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
