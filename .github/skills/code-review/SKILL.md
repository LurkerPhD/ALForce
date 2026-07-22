---
name: code-review
description: 'Strict code reviewer: systematically detects hardcoded values, special-case logic, environment-specific branches, debug artifacts, and non-generic patterns. Returns severity-ranked findings with abstraction directions. Trigger words: code review, review, audit, inspect code, check code, code reviewer, 代码审查.'
argument-hint: '[file(s) or glob pattern] — Review code for anti-patterns and hardcoded logic'
user-invocable: true
---

# code-review — General-Purpose Code Reviewer (No-Special-Case)

> **Iron Rule:** Any code must be general-purpose. Logic tied to specific data,
> environments, users, or scenarios is a blocking defect. This skill detects and
> reports such violations; it never suggests fixes with real business values.

## When to Use

- Before merging a PR, to catch hardcoded or environment-specific logic
- After writing new code, to verify generality
- When debugging, to check if the root cause is a special-case workaround
- As a pre-TDD step: if code is already hardened, extract before fixing

## Review Checklist (Blocking if Violated)

| # | Rule | Severity |
|---|------|----------|
| 1 | No hardcoded specific values (IDs, names, tokens, IPs) driving logic | 🔴 Blocking |
| 2 | No single-scenario branches without a configurable abstraction | 🔴 Blocking |
| 3 | No debug / temporary / commented-out code ("TODO: remove", `console.log`, `print("here")`) | 🔴 Blocking |
| 4 | No exception swallowing without a general recovery mechanism | 🔴 Blocking |
| 5 | No environment-keyed behavior (`if env == "prod"`) in core logic | 🔴 Blocking |
| 6 | No magic numbers without a named constant and documented origin | 🟡 Warning |
| 7 | No copy-paste code blocks (>3 lines identical) that should be extracted | 🟡 Warning |
| 8 | No dead code paths that exist for a single (now-removed) scenario | 🟡 Warning |
| 9 | Functions over 50 lines without a clear single responsibility | 🟢 Suggest |
| 10 | Inconsistent error handling (some callers check, others don't) | 🟢 Suggest |
| 11 | **Speculating about test behavior without running the test** — every claim about PASS/DIFF/FAIL must cite `scripts/verify_behavior.py <test> -i <N>` output | 🔴 Blocking |

## Output Format

For each violation, emit exactly:

```
### Finding N
- **Severity:** 🔴 blocking / 🟡 warning / 🟢 suggest
- **Violation:** (which rule)
- **Location:** file:line ~ line
- **Impact:** (concrete consequence of this pattern)
- **Direction:** (abstract design solution — no real data values)
```

After all findings, if systemic, add:

```
## Architecture Concern
(one paragraph on the structural anti-pattern and refactor direction)
```

## Constraints on Output

- **Never** output example code containing real business data, user IDs, environment names, or project-specific values.
- When suggesting an abstraction, show only the interface / trait / protocol skeleton — name placeholders generically (`type Strategy interface { ... }`, `abstract class Handler`).
- Be specific about *what* is wrong and *why*, but generic about the replacement.
- Use calm, professional language. No exclamation marks or emotional framing.

## Principles

1. **Generality is correctness.** If code only works for one scenario you know about, it is broken for all you don't.
2. **Configuration defeats hardcode.** Anything that varies by context must be externally configurable.
3. **Abstraction defeats branching.** If a new scenario requires a new `if` branch, you need a strategy/plugin/registry instead.
4. **Explicit error paths.** Every error must either be handled by the caller, propagated, or logged with enough context to diagnose.
5. **Minimal but complete.** Code should do one thing, handle all valid inputs for that thing, and delegate the rest.

## Workflow

```
User provides code (file path / selection / PR diff)
       │
       ▼
┌─────────────────────┐
│ 1. Line-by-line scan│  Detect any rule violation
└──────────┬──────────┘
           │
           ▼
┌─────────────────────┐
│ 2. Severity ranking │  Blocking > Warning > Suggest
└──────────┬──────────┘
           │
           ▼
┌─────────────────────┐
│ 3. Impact analysis  │  What breaks when context changes?
└──────────┬──────────┘
           │
           ▼
┌─────────────────────┐
│ 4. Abstraction dir. │  Pattern skeleton, no real data
└──────────┬──────────┘
           │
           ▼
┌─────────────────────┐
│ 5. Architecture note│  If systemic, suggest refactor
└─────────────────────┘
```
