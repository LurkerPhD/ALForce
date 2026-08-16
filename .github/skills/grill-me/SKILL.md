---
name: grill-me
description: 'Interview the user relentlessly about every aspect of a plan until both sides reach a shared understanding, walking each design decision tree branch one by one. Trigger words: grill me, 拷问, 盘问计划.'
argument-hint: '[<plan or topic>] — Relentless Q&A to align on a plan'
user-invocable: true
---

Interview me relentlessly about every aspect of this plan untile we reach a shread understanding.

Walk down each branch of the design tree. resolving dependencies between decisions on-by-one.

## 临时文件约束 (Temp-file constraint)

任何临时文件（临时脚本、日志、调试输出、中间产物）只允许写入被 `.gitignore` 覆盖的目录（如 `/tmp/opencode`、`build_*/`、`tests/cache/` 等）；严禁写入任何未被 `.gitignore` 覆盖的目录。
