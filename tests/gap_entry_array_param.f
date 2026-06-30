C     Test: ENTRY array parameter passed to CALL — must not be wrapped
C     in F2C_ABI_PROC() by the callback detection logic.
C
C     Bug: In _emit_subroutine_entry, ENTRY array parameters (inheriting
C     dimensions from parent declarations) were not registered in
C     _local_var_types.  When the ENTRY body accesses arr(1) (parsed as
C     FunctionCall before declaration resolution), the array name enters
C     _current_func_call_names.  A subsequent CALL passing the array as
C     an argument then triggers callback detection
C     (F2C_ABI_PROC(arr) instead of passing the array pointer).
C
C     Fix: self._local_var_types[pname_low] = ptype in the pdims branch
C     of _emit_subroutine_entry (line 6905 in generator.py).
C
C     Trigger pattern:
C       1. ENTRY point with REAL array parameter (dimensions inherited from parent)
C       2. ENTRY body accesses arr(1) —→ FunctionCall AST node puts "arr" in call_names
C       3. CALL helper(arr) — without the fix, "arr" is in call_names but not
C          in local_var_types, so generator emits F2C_ABI_PROC(arr)
      subroutine main_entry(x, arr)
      real x
      real arr(4)
      entry process_arr(x, arr)
      arr(1) = x
      arr(2) = x * 2.0
      arr(3) = x * 3.0
      arr(4) = x * 4.0
      call sum_arr(arr)
      call sum_arr(arr)
      return
      end

      subroutine sum_arr(arr)
      real arr(4)
      real total
      total = arr(1) + arr(2) + arr(3) + arr(4)
      write(6, *) int(total)
      return
      end

      program prog
      real result(4)
      call process_arr(3.0, result)
      end
