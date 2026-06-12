# read_test_1_iostat Test Case Fix

## What was fixed

`test/read_test_1_iostat.f` tests internal file writes and reads with `iostat=`, `err=`, and `end=` specifiers on a `READ` statement with an internal file (character buffer).

## Problem

The test writes a single character `'7'` to a `CHARACTER*1` buffer, then reads it back with format `(a3)` into a `CHARACTER*3` variable. Since the buffer has only 1 character and the read expects 3, this triggers record exhaustion. The test uses `iostat=ios`, `err=100`, and `end=200` to handle the error condition.

## Fix

This test case was already passing with the existing runtime implementation. The `f2c::read_str` class in `runtime/io.h` correctly:

1. Reads from the internal string buffer
2. Sets the `iostat` value via the `.iostat()` method
3. Supports `.ok()` and `.was_eof()` for `err=` and `end=` label branching
4. Handles record exhaustion (reading past the available characters in the buffer)

## Generated C++ code

The generated code uses the runtime's `f2c::sprintf` for internal writes and `f2c::read_str` for internal reads, with conditional branches for `err=`, `end=`, and `iostat=` specifiers.

## Impact

- `[x] read_test_1_iostat` — PASS (was in build-fail list, now PASS)

No changes to runtime or pipeline scripts were needed — the existing infrastructure already handles internal file reads with iostat/err/end specifiers.
