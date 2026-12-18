# 单一真源、枚举守卫与详细反例（铁律 16/17/14/3/6d/2/12）

> 当发现**枚举型**词汇表被多处并列消费或疑为“守卫自指/陈旧名/静默兜底”时必读。

## 铁律 16 — 枚举型词汇表五条细则与历史案例

1. **单一权威**：成员集合只声明一处，放在 `src/alforce/` 顶层或 `abi/` 等双方可 import 的层（因 `passes/` 与 `lowering/` 互不可 import）。
2. **全体性守卫四段齐全**：
   - **派生而非列出**：从代码反射（`dataclasses.fields` / `typing.get_type_hints`）或 AST 扫描（`return "<literal>"` / `== "<literal>"`）派生；**在测试里再列一遍清单 = 第三份手工副本（自指）**。
   - **双向**：生产 → 权威 **且** 权威 → 消费（单向在变异下会静默通过）。
   - **非平凡下界**：`assert len(TABLE) >= N`，N 写死并注明动机（例如 `HIR_EXPR_ATTRS_BY_CLASS` 曾因构建时机错误静默只装 6/35）。
   - **无陈旧名**：权威中每个名字必须对应真实存在的字段/函数；**陈旧名比缺失更坏**。
3. **守卫落点**：放 `tests/unit/test_*.py`（自动发现、进门禁 TEST 1），禁止新建零散脚本。
4. **行为型测试 ≠ 全体性守卫**：手写 19 项清单的行为测试装好后仍会连续漏新成员，必须“行为测试守语义 + 派生守卫守完备性”并存。
5. **变异验证**：写完守卫必须回撤修复确认开火 + 新增一个未登记成员确认开火。

### 候选枚举分派 AST 扫描命令

```bash
python3 - <<'PY'
import ast, pathlib
for f in sorted(pathlib.Path('src').rglob('*.py')):
    if '__pycache__' in str(f): continue
    try: tree = ast.parse(f.read_text(errors='ignore'))
    except SyntaxError: continue
    for fn in [n for n in ast.walk(tree)
               if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
        lits = set()
        for c in ast.walk(fn):
            if isinstance(c, ast.Compare):
                for op, comp in zip(c.ops, c.comparators):
                    if (isinstance(op, (ast.Eq, ast.NotEq))
                            and isinstance(comp, ast.Constant)
                            and isinstance(comp.value, str)
                            and len(comp.value) >= 3):
                        lits.add(comp.value)
            if (isinstance(c, ast.Return) and isinstance(c.value, ast.Constant)
                    and isinstance(c.value.value, str) and len(c.value.value) >= 3):
                lits.add(c.value.value)
        if len(lits) >= 3:
            print(f"{f}:{fn.lineno} {fn.name}()  {len(lits)} 臂  {sorted(lits)[:6]}")
PY
```

### 已建权威参照（均已清空并有四段守卫）

| 词汇表 | 类型 | 权威与守卫 |
|---|---|---|
| ABI 类 | 枚举型 | `src/alforce/abi/arg_classes.py` + `tests/unit/test_abi_class_authority.py` |
| INQUIRE 目标属性名 | 枚举型 | `src/alforce/io_specifiers.py` + `tests/unit/test_io_specifier_authority.py` |
| `_CHAR_EXPR_IO_SPECS` | 枚举型 | 同 `src/alforce/io_specifiers.py` |
| AST/HIR/CppIR 属性表 | 枚举型 | `HIR_EXPR_ATTRS_BY_CLASS`、`CONSTRUCT_BODY_ATTRS`、`cpp_stmt_body_attrs` 及对应 `test_*_authority.py` |

> 关键前置教训：`IoStatement` 若把 9 个说明符用 `setattr` 动态塞入、`dataclasses.fields()` 读不到，则“从节点推导”在原理上不可行。必须**先把权威补成真的可推导**。

---

## 铁律 17 — 未知值分派静默兜底反例

- **反例**：`call_lowering` 对未识别 ABI 类默认走 `f2c_arg(x)` 而不带隐藏字符串长度，导致 `CHARACTER` 实参静默丢失长度槽。
- **更坏的反例**：配套单测 `test_unknown_abi_default_f2c_arg` 曾把兜底行为断言为正确行为（守卫与缺陷同形）。审核测试时需区分“契约”还是“缺陷的固化”。

---

## 铁律 14 / 3 / 6d / 2 / 12 — 检测与反例

- **铁律 14（死代码 / 重复实现）**：`WRAPPER_CLASSES` 定义却无人引用、`subroutine_dummy` 有消费臂无生产者、`arg_abi` docstring 列了不存在成员而漏掉现存成员。检测：
  ```bash
  python3 -m vulture src/ --min-confidence 80
  grep -rn "def _[a-z_]*(" src/ | awk -F: '{print $3}' | sort | uniq -d
  ```
- **铁律 3（禁手拼 mangling）**：统一走 `safe_ident()` / `emit_abi_func_name()`。检测：`grep -rnE '\bname\s*\+\s*["'\''_]' src/ --include="*.py"`
- **铁律 6d（禁文本前缀猜 ABI 名）**：命名规则唯一出处为 `abi/mangle.py` + `abi/names.py`。检测：`grep -rnE '\.startswith\(.(_f2c_|__f2c)' src/`
- **铁律 2（禁硬编码 `f2c::xxx`）**：真源为 `intrinsics.py`、`type_mapping.py`、`abi/names.py`。检测：`grep -rnE '"f2c::' src/ --include="*.py" | grep -vE '(intrinsics|type_mapping)\.py'`
- **铁律 12（KIND × flag 穷尽）**：`python3 -m pytest tests/unit/test_type_reverse_authority.py tests/unit/test_abi_types.py -q`
