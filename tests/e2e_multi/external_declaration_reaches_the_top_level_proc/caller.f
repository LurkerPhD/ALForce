C 调用方用**语句**形式声明 EXTERNAL (`EXTERNAL SISNANX`), 这正是语料
C benchmarks/lapack/SRC/sgebal.f 的写法:
C
C     LOGICAL            SISNAN, LSAME
C     EXTERNAL           SISNAN, LSAME, ISAMAX, SLAMCH, ...
C     IF( SISNAN( C+CA+RRA ) ) THEN
C
C SISNAN 是独立的 SRC/sisnan.f; LAPACK 还有 SRC/la_xisnan.F90, 同名过程是
C LA_ISNAN 的实现 —— 只按过程名作键的 module_proc_map 曾让模块过程在全球抢到
C 这个名字, 调用被 mangling 成模块符号:
C   sgebal.cpp:161: error: '__la_xisnan_MOD_sisnan' was not declared in this scope
C
C 夹具必须同时有**两个定义**: 只有一个时没有名字可抢, 两种转换都对(实测
C sgebal.f 单独转译时 SISNAN 解析成裸名 —— 这正是单文件探针看不见它的原因)。
C 调用方**不** USE 那个模块 —— 语料里 dgebal 也没有; 这与语料同形。(“USE 面板”
C 由 tests/codegen_check_multi/external_declaration_beats_a_module_procedure 的
C user.f 覆盖。)
C
C 顶层返回 .FALSE.、模块过程返回 .TRUE., 于是绑错是一次翻转的 T/F; 绑到一个
C 模块该调用方从未要过的 mangled 名则是构建失败。
C
C 迁移自 tests/unit/test_external_beats_module_proc.py (2026-10-11)。
      PROGRAM PCALLER
      LOGICAL SISNANX, R
      EXTERNAL SISNANX
      REAL V
      V = 1.0
      R = SISNANX( V )
      IF ( R ) THEN
         WRITE(*,'(A)') 'EXT=T'
      ELSE
         WRITE(*,'(A)') 'EXT=F'
      END IF
      END
