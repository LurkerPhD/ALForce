# fix: equivalence_11 — Local-to-local array EQUIVALENCE with offset (pointer arithmetic and group span)

## 问题描述

`test/equivalence_11.f` 包含两组局部数组的 EQUIVALENCE，且都有非对齐偏移：

```fortran
program prog
dimension ns2(2), ns3(3), ns4(4), ns5(5)
equivalence (ns2(2), ns3(1))
equivalence (ns5(1), ns4(4))
save
do i=1,2
  ns2(i) = 20+i
enddo
do i=1,3
  ns3(i) = 30+i
enddo
do i=1,4
  ns4(i) = 40+i
enddo
do i=1,5
  ns5(i) = 50+i
enddo
write(6, *) ns2
write(6, *) ns3
write(6, *) ns4
write(6, *) ns5
end
```

预期内存布局：
- 第一组偏移：`ns2(2)` = `ns3(1)`，span 4 个元素 [ns2(1)..ns3(3)]
- 第二组偏移：`ns5(1)` = `ns4(4)`，span 8 个元素 [ns4(1)..ns5(5)]

修复前生成的 C++ 代码存在两个问题：
1. 基数组 `ns2` 尺寸为 3（仅按别名大小扩展，未考虑偏移），实际需要 4
2. 别名指针 `ns3 = ns2` 没有偏移量，应为 `ns3 = ns2 + 1`
3. `ns4 = ns5` 偏移为负，且基数组 `ns5` 尺寸不够

## 修改方案

### 1. 修复别名指针偏移 (`generator.py` — `_emit_equivalence_refs`)

局部数组别名作为指针时，计算 0-based 偏移：

```
alias_ptr = base_ptr + (base_indices[0] - alias_indices[0])
```

当偏移为 0 时保持原样，非零时生成 `base + offset`。

### 2. 修复基数组尺寸扩展 (`generator.py` — `_emit_program_body_prefix`)

计算整个 EQUIVALENCE 组的实际 span：

```
group_span = max(base_size, ptr_off + alias_size)
```

其中 `ptr_off` 是别名相对于基数组的 0-based 指针偏移。

### 3. 修复负偏移交换 (`generator.py` — expansion loop)

当 `ptr_off < 0`（别名起始位置在基数组之前），交换 base 和 alias：
- 原别名成为新的基数组，原基数组成为新的别名
- 更新 `equiv_map` 和 `equiv_names` 确保代码生成正确
- 交换后偏移为正，且基数组尺寸覆盖整个 group span

### 4. 保存原始 WRITE 尺寸 (`generator.py`)

基数组尺寸扩展后会影响 WRITE 输出的元素个数。保存原始声明尺寸并用 `_equiv_write_sizes` 记录。
在 WRITE 标识符处理时检查此字典，使用原始尺寸而非扩展后的尺寸。

### 5. 跳过符号索引的处理

当索引值为参数名（如 `ione`）而非整数字面量时，跳过偏移计算（视为 0），避免负偏移导致
非法 C++ 指针运算。

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/codegen/generator.py` | 修复 `_emit_equivalence_refs` 中局部数组指针偏移；修复 expansion loop 中 group span 计算；添加负偏移交换逻辑；添加 `_equiv_write_sizes` 保存原始输出尺寸；添加符号索引跳过逻辑 |

## 测试结果

```
$ python3 run.py --fc ifort --int8 --real8 --clean equivalence_11
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS equivalence_11
...
```

回归测试（8 个相关案例均 PASS）：
```
equivalence_02  PASS
equivalence_03  PASS
equivalence_08  PASS
equivalence_09  PASS
equivalence_10  PASS
equivalence_11  PASS
equivalence_mixed  PASS
equivalence_repeated  PASS
```
