C gap_char_array_format_dummy.f — 来源: NASTRAN-95 source/mis/ofppnt.f
C 生产周期: TEST 3 (NASTRAN all-C++)  失败: BUILD_FAIL
C
C 判别性变体: gap_char_array_format.f 把 FMT 声明成**局部** CHARACTER*1
C FMT(10) (→ f2c::arr, 已有字符数组格式重载), 而 ofppnt.f 的 FMT 是**哑元**
C (→ f2c::farrs_view, 当时无重载) —— 同一个 Fortran 构造 WRITE(unit, chars),
C 两种容器, 而原样本只跨到了有重载的那一种。
C
C 根因(权威): "它是格式说明符" 由**元素类型**决定(fstring<M>), 不由容器名
C 决定。原实现按容器名写死了 arr / fixed_arr 两个重载, 故每新增一个数组族
C 都有构造静默地无重载可用。修法在 write.h: 约束改为元素类型 is_fstring<E>。
C
C Fortran:   通过 (输出 "  1  2  3")
C deepf2c:   失败 (no matching function for call to
C            'write(f2c::common_ref<int>&, f2c::farrs_view<f2c::fstring<1>,1200,1>&)')
C
C 注意 FMT 必须是**哑元**: 局部的 CHARACTER*1 FMT(1200) 在两种实现下都
C 走 f2c::arr, 故局部的样本判别不出这个缺陷 —— 这是本用例存在的理由。
      PROGRAM GAP_CHAR_ARRAY_FORMAT_DUMMY
      INTEGER OUT(3)
      CHARACTER*1 FMT(1200)
      DATA OUT / 1, 2, 3 /
C     逐元素赋值(不能 DATA 5 个值初始化 1200 元素数组); 其余留空格,
C     Fortran 格式处理器忽略格式串尾随空格。
      FMT(1) = '('
      FMT(2) = '3'
      FMT(3) = 'I'
      FMT(4) = '3'
      FMT(5) = ')'
      CALL PRT (OUT, FMT, 3)
      END

      SUBROUTINE PRT (OUT, FMT, NWDS)
C     FMT 是哑元 —— 转换后是 farrs_view, 不是 arr
      CHARACTER*1 FMT(1200)
      INTEGER OUT(NWDS)
      INTEGER K
      WRITE (6, FMT) (OUT(K), K=1, NWDS)
      RETURN
      END
