# fix: prevent generator state leak when a unit fails

## 问题描述

NASTRAN 的 `mis/cdetm.f` BUILD_FAIL 编译错误：
```
cdetm.cpp:877: error: invalid types 'f2c_real {aka float}[int]' for array subscript
  std::fill(&y[0], &y[0] + 3, (lu * ((yu * xvr) - (xu * yvr))));
```

Fortran 源码中 `Y` 是隐式标量 (REAL，无 DIMENSION)，但生成的 C++ 将其当作
`std::array` 处理，导致编译错误。

## 根因

`mis/bound.f` 声明了 `DOUBLE PRECISION Y(3)`。当 pipeline 批量处理 1846 个源码文件时，
generator 的 `_declared_dims` 字典（`{'y': [3]}`）在 bound.f 生成失败后泄漏到
下一个文件 cdetm.f，使得 cdetm.f 中的标量 `y` 被错误地当作 DIMENSION(3) 数组。

问题发生在 `_process_units()` 方法中：当某个 unit 的 `_emit_unit()` 抛出异常时，
`try/except` 执行 `break` 跳过了 `_declared_dims` 的 save/restore 代码。
泄漏的状态影响所有后续处理的文件。

## 修复

在 `_process_units()` 的异常处理代码块中，在 `break` 之前添加
`_declared_dims` 的 restore：

```python
except Exception as _e:
    # ... error handling ...
    # Restore _declared_dims even on error
    self._declared_dims.clear()
    self._declared_dims.update(saved_dims)
    self.output_lines = []
    break
```

## 变更文件

- `src/codegen/generator.py`: 在异常处理中添加 `_declared_dims` 的恢复
