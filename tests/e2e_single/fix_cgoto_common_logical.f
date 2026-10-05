      PROGRAM TEST_FIX
C
C     Minimal test for two fixed alforce issues:
C
C     Issue 1 — Computed GOTO targeting DO loop terminal label
C       Without fix: generator emits 'goto label_N' but only
C       'label_N_cont' exists → compile error "label used but not defined"
C       With fix: 'continue;' is emitted (jumps to next loop iteration)
C       Source: benchmarks/NASTRAN-95/source/mis/cmcase.f line 169
C       Fix: src/codegen/generator.py — _emit_computed_goto()
C
C     Issue 2 — COMMON LOGICAL .OR. / .AND.
C       Without fix: common_ref<f2c_logical> || common_ref<f2c_logical>
C       is ambiguous between built-in operator||(bool, bool) and
C       f2c_logical::operator||(f2c_logical, f2c_logical) → compile error
C       With fix: dedicated overloads resolve the ambiguity
C       Source: benchmarks/NASTRAN-95/source/mis/cmcase.f line 226
C       Fix: src/runtime/common.h — operator||/operator&& overloads
C
      LOGICAL IAUTO, CONECT
      COMMON /FIXTEST/ IAUTO, CONECT
C
      IAUTO = .TRUE.
      CONECT = .FALSE.
C
C     === Test 1: Computed GOTO to DO loop terminal ===
C     GO TO (100, 200, 100), J  — labels 100, 100 target the loop end
      J = 2
      DO 100 I = 1, 3
      GO TO (100, 200, 100), J
  100 CONTINUE
C
C     === Test 2: COMMON LOGICAL .OR. ===
  200 CONTINUE
      IF (.NOT. (IAUTO .OR. CONECT)) THEN
          PRINT *, 'FAIL-OR'
      ELSE
          PRINT *, 'PASS-OR'
      END IF
C
C     === Test 3: COMMON LOGICAL .AND. ===
      IF (IAUTO .AND. .NOT. CONECT) THEN
          PRINT *, 'PASS-AND'
      ELSE
          PRINT *, 'FAIL-AND'
      END IF
      END
