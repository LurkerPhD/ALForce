C CODEGEN_CHECK
C 同名单元的作用域必须按**单元实例**分开, 不能按名字合并。
C
C 语料事实(edd 门禁 TEST 5: BLAS _64 的 error-exit 测试全灭):
C benchmarks/lapack 里有 14 个 SUBROUTINE XERBLA, 其中两个的 /SRNAMC/ 成员
C 长度不同:
C
C     TESTING/EIG/xerbla.f:90     CHARACTER*32       SRNAMT
C     BLAS/TESTING/sblat2.f:3413  CHARACTER*10       SRNAMT
C
C 整目录转换后 sblat2.cpp 的 xerbla 拿到了 32:
C
C     void xerbla(...) {  f2c::common_ref<f2c::fstring<32>> srnamt = {};   // 错, 应 10
C     void MAIN__()   {  f2c::common_ref<f2c::fstring<10>> srnamt = {};   // 对
C
C fstring<32> 按 32 字符读那块 10 字节的 COMMON, 其后的内存是 NUL 而非空格
C -> LEN_TRIM(SRNAMT) = 32 -> SRLEN = MIN(LEN_TRIM(SRNAME), 32)。
C
C XERBLA 用它做名字比对(sblat2.f:3431):
C
C       SRLEN = MIN(LEN_TRIM(SRNAME), LEN_TRIM(SRNAMT))
C       IF( SRNAME(1:SRLEN).NE.SRNAMT(1:SRLEN) )THEN
C
C * _64(ILP64)变体: SRNAME = 'SGEMV_64 ' -> LEN_TRIM = 8 ->
C   SRLEN = MIN(8, 32) = 8 -> 比 'SGEMV_64' vs 'SGEMV   ' -> **不等,
C   每个 error-exit 用例都失败**(sblat2_64.out 里 "6 RUN, 6 FAILED")。
C * 非 64 变体: SRNAME = 'SGEMV ' -> LEN_TRIM = 5 -> SRLEN = MIN(5, 32) = 5
C   -> 前 5 个字符**相等** —— 侥幸躲过, 这就是为什么只有 _64 暴露。
C
C 根因: ScopedSymbolTable._unit_scope 按单元名索引
C (symbol_collector._scope_name_for 只返回小写单元名), 而 enter_scope **故意**
C 让同名单元共用一个 dict(注释说是为了不丢 MYSTRAN 那三个 CONTAINS
C GET_MAX_MIN_ABS 的声明)。于是转 BLAS 的 XERBLA 时 lookup_current('srnamt')
C 命中的可能是 EIG 那个 CHARACTER*32。**单文件**转是对的, **整目录**转才错。
C
C 为什么两个源文件必须分开: 合并进一个文件就不是同名单元了, 判别力消失。
C 单元本文件的这个 XERBLA 声明 SRNAMT 为 CHARACTER*32。
C CHECK: HAS f2c::fstring<32>
      SUBROUTINE XERBLA( SRNAME, INFO )
      IMPLICIT NONE
      INTEGER            INFO
      CHARACTER*(*)      SRNAME
      CHARACTER*32       SRNAMT
      COMMON             /SRNAMC/SRNAMT
      SRNAMT = 'EIG32'
      RETURN
      END
