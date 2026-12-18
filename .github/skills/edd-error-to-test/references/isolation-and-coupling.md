# 隔离归因、Stem .cpp/.f 切换与调试工具

## 调试工具

| 工具 | 用途 |
|------|------|
| **gdb** | 单步执行 Fortran 或 C++，检查变量，崩溃回溯 |
| **perf** | 性能分析，识别热点，检测算法差异 |
| **valgrind** | 检测内存错误（未初始化读取、缓冲区溢出、泄漏） |
| **objdump / nm / readelf** | 比较 Fortran `.o` 与 C++ `.o`（`C` vs `U`、`.init_array`、弱符号） |
| **strace** | 比较 Fortran 与 C++ 的系统调用序列 |
| **diff / xxd / hexdump** | 二进制级别的输出比较 |
| **isolate_stem_check.py** | `.github/skills/edd-error-to-test/scripts/isolate_stem_check.py`：按隔离状态重建并验证单个 stem（自动含 MODULE 消费者闭包） |

## 复核失败归因 — 只有目标 stem 转 cpp（区分单 stem 缺陷与背景回归）

当无法确定是目标 stem 的 `.cpp` 引入缺陷，还是先验 `PASS` stem 回归/耦合造成时，使用一键隔离检查：

```bash
python3 .github/skills/edd-error-to-test/scripts/isolate_stem_check.py \
    --stem EMG4/MITC4.f90 \
    --config configs/f2c_mystran.json \
    --deck-dir vic/7/S30 \
    --keep
```

- **MODULE 生产者自动补闭包**：若目标 stem 定义了 MODULE，脚本会自动将其传递消费闭包一起设 `PASS`。
- **判别**：
  - **实验 A（`isolate_stem_check.py`）FAIL**：目标 stem（或其 MODULE 闭包）自身已能复现失败 → 围绕它提取最小案例。
  - **实验 A PASS**：目标 stem 单独无害；用下方实验 B 核对是否属跨 stem 耦合或背景消退。

## 控制 Stem 的 `.cpp`/`.f` 切换 — 标准方法（禁止修改真实 `f2c_state.json`）

`f2c_state.json` 只是 `<repo>/.alforce/state.db` 的只读导出视图，排查时只复制副本到 `/tmp` 并驱动 `generic_builder.py` + `alcorpora.verify.cli`：

```bash
# 1. 建立副本（真实 f2c_state.json 与 state.db 不动）
cp build_nastran/f2c_state.json /tmp/f2c_state.debug.json

# 2. 只修改副本的 stem_status：PASS/WIP -> .cpp，TODO/其它 -> 原始 .f
python3 -c "
import json
p = '/tmp/f2c_state.debug.json'
s = json.load(open(p))
s['stem_status']['mis/akapm.f'] = 'TODO'
json.dump(s, open(p, 'w'), indent=2)
"

# 3. 用协议驱动的通用 builder 构建到独立目录
python3 scripts_v2/edd/generic_builder.py \
    --config configs/f2c_nastran95.json \
    --f2c-state /tmp/f2c_state.debug.json \
    -b build_nastran/debug_cpp

# 4. 用 alcorpora.verify.cli 跑单个 case（不使用已删除的 scripts_v2.edd.bench_cli）
PYTHONPATH=ALCorpora python3 -m alcorpora.verify.cli build_nastran \
    --exe build_nastran/debug_cpp/bin/nastran \
    --case <TEST>

# 5. 排查结束清理临时文件
rm -f /tmp/f2c_state.debug.json && rm -rf build_nastran/debug_cpp
```

## 步骤 6 对照实验 A/B（多文件测试仍 PASS 时）

当单文件与直观多文件测试均 PASS 时，做明确分开的 A/B 对照：

- **实验 A（仅目标 stem + MODULE 闭包 `PASS`，其余 `TODO`）**：使用上方 `isolate_stem_check.py`。
- **实验 B（先验所有 `PASS` + 目标 stem 同为 `PASS`）**：在 `/tmp/f2c_state_coupled.json` 保留所有原 `PASS` 并把目标 stem 置 `PASS`，用 `generic_builder.py` + `alcorpora.verify.cli` 复测：
  - **A FAIL**：仅目标 stem 闭包已复现失败 → 提取该 stem（或闭包）案例。
  - **A PASS 且 B FAIL**：说明属于与先验 `PASS` 集合并存时的**跨文件耦合/符号/布局冲突**（注意：仅凭这一次对照不能直接断言是哪一种单一机制，需配合 `nm` / COMMON 布局 / 对副本二分逐步剔除先验 `PASS` stem 找出真正耦合对象后再建多文件案例）。
  - **A PASS 且 B PASS**：当前已无法复现 → 绝不强行编造无效测试；按 `configs/config.json` 交回实测证据与状态（或 `NOISE_SUSPECTED` 证据）并停止。

## 安装缺失工具

需要缺失的调试工具时，优先尝试系统包管理器（无权限时注明限制并改用现有工具）：
- Debian/Ubuntu: `sudo apt-get update && sudo apt-get install -y gdb valgrind binutils strace`
- RHEL/Fedora: `sudo dnf install -y gdb valgrind binutils strace`
