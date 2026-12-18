# EDD 调查前哨与 BUILD_FAIL 定位

## 步骤 1 — 识别失败的 Stem

从目标构建目录读取 `f2c_state.json`。状态为 `BUILD_FAIL`、`DIFF`、`TIMEOUT`
或当前循环中任何非 PASS 状态的 stem 是排查起点（`f2c_state.json` 是 `.alforce/state.db` 的只读导出视图，只读不写）：

```bash
python3 -c "
import json
state = json.load(open('build_nastran/f2c_state.json'))
fails = {k: v for k, v in state.get('stem_status', {}).items() if v != 'PASS'}
print(json.dumps(fails, indent=2))
"
```

如果多个 stem 失败，选择**第一个**（字母顺序最早）作为主要嫌疑人；其余 stem 单独调查。

## 步骤 2 — 分类失败

检查 `<target_dir>/f2c_log/<stem>.log`（或 `pipeline.log` / 循环日志）：

| 失败模式 | 检测方法 | 下一步 |
|---------|---------|--------|
| **BUILD_FAIL** | 构建日志中的编译或链接错误 | 下文「步骤 3a」 |
| **DIFF** | 基准测试报告 `FAIL` 并带有差异输出（含数值/行偏移 DIFF 与 CRASHED 崩溃） | [`crash-and-diff.md`](crash-and-diff.md) |
| **TIMEOUT** | 测试超过时间限制 | [`crash-and-diff.md`](crash-and-diff.md) |
| **F2C_FAIL** | 转译/解析期直接报错 | 先白盒读取 `.f2c_work/*.json` 与 `src/alforce/` 抛出点，按 [`../../f2c-error-to-test/SKILL.md`](../../f2c-error-to-test/SKILL.md) 缩减 |

## 步骤 3a — 构建失败（BUILD_FAIL）

`.cpp` 翻译编译或链接出错。常见原因：
- alforce 生成了无效的 C++ 语法
- 缺少类型声明、头文件或前向声明
- 模板/描述符实例化失败或跨单元符号错配

**流程：**
1. 读取**原始 Fortran 源文件**与**生成的 C++** `<target_dir>/cpp_candidates/<dir>/<stem>.cpp`（及对应 `.h`）。
2. 在构建日志中找到**第一个错误**——这是 `g++` 拒绝的那一行。
3. 将该行回溯到原始的 Fortran 语法。
4. **定位生成错误 C++ 的 Python 源码：**
   - 在 `src/alforce/`（`parser/`、`passes/`、`lowering/`、`cpp_ir/`、`runtime/`）中搜索错误中出现的诊断消息、IR 字段或 C++ 发射模式。
   - **隔离运行排查时必须使用 `/tmp` 副本与临时 `-b` 输出目录**，绝不修改真实 `f2c_state.json` 或覆盖工作中的 `build_*` 目录：
     ```bash
     cp configs/f2c_nastran95.json /tmp/debug_cfg.json
     # 修改 /tmp/debug_cfg.json 的 target_dir 到 /tmp/debug_build 后调用 run_pipeline.py 或 generic_builder.py
     ```
   - ⚠️ **找到根本原因后，绝不直接修改 `src/`**；构建只包含该语法/语义模式的最小复现案例（[`case-construction.md`](case-construction.md)）。
5. 验证：Fortran 4 配置基线通过 ✓，alforce 生成的 C++ 编译失败 ✗。
