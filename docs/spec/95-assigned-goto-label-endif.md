# Fix assigned GOTO and labeled ENDIF for goto_assigned_2

## Problem

`test/goto_assigned_2.f` failed with **C++编译失败 (build)**. The test uses Fortran's obsolescent **ASSIGN** statement and **assigned GOTO** (`goto i`) alongside a **labeled END IF** (`5 end if`), which are legacy F77 features that modern compilers support but the transpiler did not handle correctly.

Fortran source:
```fortran
if (1 .eq. value) then
    assign 10 to i
else if (2 .eq. value) then
    assign 15 to i
else if (3 .eq. value) then
    assign 20 to i
else
    print *, '输入有误！'
    stop
5 end if
goto i
10 continue
write(*,*) 'jumped into label 10.'
assign 25 to i
goto 5
...
```

## Root Causes

Three independent issues combined:

### 1. Parser: `parse_assign()` skipped everything

`parse_assign()` consumed the ASSIGN token and called `skip_to_eol()`, returning an empty `ASTNode(NodeType.ASSIGNED_GOTO)`. The label number and variable name were discarded entirely.

**Fix**: Parse `ASSIGN label TO var` into a proper `Assignment` node (`Assignment(target=Identifier(name=var), value=Literal(value=label))`).

### 2. Parser: `parse_if()` did not handle labeled ENDIF/ELSE/ELSEIF

In all three body loops (THEN, ELSE, ELSEIF), the parser checked for `ENDIF`/`ELSE`/`ELSEIF` keywords using `self.match()`. When these keywords had a label prefix (e.g., `5 ENDIF`), the current token was a `LABEL` token, not the keyword. The check failed, and `parse_statement()` silently consumed both the label and ENDIF, returning `None`. The loop continued parsing subsequent lines as part of the wrong block — all statements after `5 end if` were incorrectly appended to the `else_body` of the innermost `IfBlock`.

**Fix**: Added `_peek_if_end()` helper that peeks past LABEL tokens to detect block-ending keywords. Also handles `ELSE IF` (two tokens) as `ELSEIF`, and `END IF` (two tokens) as `ENDIF`. Added `_consume_end_if()` to properly consume the ENDIF while recording the label onto `IfBlock.endif_label`.

### 3. Generator: assigned GOTO only emitted a comment

`_emit_goto()` emitted `// assigned GOTO (target: i)` for assigned GOTO statements, which is a no-op at runtime. This completely broke the control flow.

**Fix**: Collect all labels in the function body via pre-scan (`_collect_assign_target_labels()`), then emit an `if … else if … goto` chain for each possible target label.

### 4. Generator: endif_label not emitted

Even after the parser fixed the AST structure, `label_5:` (target of `goto 5`) was not emitted. The label was lost because it was attached to the ENDIF statement, not to an AST node.

**Fix**: Added `endif_label` field to `IfBlock` AST node. The generator emits `label_N:` after the if-block's closing brace.

## File Changes

### `deepf2c/ast_nodes.py`
- Added `endif_label: int = 0` field to `IfBlock` dataclass — stores the label attached to the END IF statement.

### `deepf2c/parser/parser.py`
- **`parse_assign()`**: Rewrote from a stub (`skip_to_eol()`) to properly parse `ASSIGN label TO var` into an `Assignment` node.
- **`parse_if()`**: Replaced the body-loop keyword checks with `_peek_if_end()` helper that handles labeled blocks and `_consume_end_if()` that records the endif label.
  - Local helper `_peek_if_end()`: Peeks past LABEL/INTEGER_LIT to recognize ENDIF/END IF, ELSEIF/ELSE IF, and ELSE keywords.
  - Local helper `_consume_end_if()`: Consumes ENDIF (possibly with label prefix), sets `IfBlock.endif_label` when a label is present.
- Removed the old `_match_if_block_kw` method (replaced by the local helpers).

### `deepf2c/codegen/generator.py`
- **`_collect_all_labels()`**: Added `include_endif_labels` parameter (default `True`).
- **`_collect_assign_target_labels()`**: New method — collects only statement labels, excluding `endif_label` values. These are valid ASSIGN targets.
- **`_emit_main()`/`_emit_subroutine()`/`_emit_function()`**: Added `self._all_func_labels = self._collect_assign_target_labels(...)` pre-scan.
- **`_emit_goto()`**: For assigned GOTO, emits `if (var == label) goto label_N;` chain for each pre-collected label.
- **`_emit_if()`**: After the closing brace, emits `label_N:` if `endif_label` is set.

## Impact

- **PASS**: `goto_assigned_2` — fixed from C++ build failure to PASS
- **No regressions**: `if_else_endif`, `if_elseif_else_endif`, `if_endif`, `if_arithmetic`, `if_test_1`, `goto_back`, `goto_computed`, `goto_assigned_1` all still pass
- Pre-existing failures (`goto_target_before_else`, `goto_forms`) unchanged
