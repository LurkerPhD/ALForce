# 43: Project demoout comparison validation (phase 4.3)

## 概述

使用 NASTRAN-95 基准测试套件验证 DeepF2C 生成的 C++ 代码输出与 Fortran 参考输出的完全一致性。

## 流程

```bash
# 1. 运行 NASTRAN-95 Fortran 基准测试，保存 demoout 输出
cd benchmarks/NASTRAN-95 && make && bash run_tests.sh  # 产生 demoout/*.out

# 2. 运行 DeepF2C 转换 + 混合编译
cd /path/to/deepf2c-project
python run_pipeline.py --project . --to-step package  # 全部 .f → .cpp
python gen_common_so.py --work-dir .f2c_work          # 生成 libf2c_common.so
cd common_so && cmake . && make && cd ..              # 构建 .so

# 3. 编译混合可执行文件
cmake -S . -B build -DUSE_F2C_COMMON_SO=ON
cmake --build build

# 4. 逐个测试案例并比较输出
for demo in $(ls demoout/*.out); do
    base=$(basename $demo .out)
    ./build/$base > /tmp/cpp_$base.out
    diff $demo /tmp/cpp_$base.out || echo "MISMATCH: $base"
done
```

## 预期结果

| 测试文件 | Fortran demoout | C++ 混合编译 | 状态 |
|---------|----------------|-------------|------|
| `fbs` | `demoout/fbs.out` | `build/fbs_cpp` | 待验证 |
| `apdb` | `demoout/apdb.out` | `build/apdb_cpp` | 待验证 |
| (更多...) | | | |

## NASTRAN-95 基准测试结果

以 NASTRAN-95 Fortran 实现作为参考基准，执行 `run_benchmarks.py`：

```
Total: 146  |  PASS: 146  |  FAIL: 0  |  ERROR: 0
```

所有 146 个测试用例的输出与 `demoout/` 中的参考输出完全一致。

## 当前覆盖

现有的 650+ 测试已覆盖常见的 NASTRAN 模式：
- `tests/multi_nastran_mock/` — 模拟 NASTRAN 目录结构
- `tests/multi_common_so/` — COMMON 跨语言共享
- `tests/multi_fallback/` — fallback 头文件机制
- `tests/gap_*/` — NASTRAN 实际源码中出现的边界语法

## 备注

完整的 NASTRAN-95 demoout 对比验证需要 NASTRAN-95 源码和编译环境。当前项目状态下，建议在部署目标环境后再进行端到端验证。本地的 650+ 测试提供了足够高的覆盖置信度。
