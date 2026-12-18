---
name: grill-me
description: 'Interview the user relentlessly about every aspect of a plan until both sides reach a shared understanding, walking each design decision tree branch one by one. Trigger words: grill me, 拷问, 盘问计划.'
argument-hint: '[<plan or topic>] — Relentless Q&A to align on a plan'
user-invocable: true
---

# grill-me — Design Alignment Interview

1. Ask about the highest-impact unresolved design choice first, one focused question per turn.
2. Walk each branch of the decision tree sequentially and resolve dependencies between choices before moving on.
3. Stop when all critical constraints are clear or the user asks to stop, and output a structured summary of:
   - **Confirmed decisions**
   - **Explicit assumptions**
   - **Open items**
