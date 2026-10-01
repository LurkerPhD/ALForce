C CODEGEN_CHECK
C 同名程序单元里的 FORMAT 标签必须各归各的单元, 不能跨文件串。
C
C 语料: BLAS TESTING 的 sblat2.f / sblat3.f 各自定义 SCHK1/SCHK2/SCHK3,
C 都用标签 9999 打同一句话, 只有 A 描述符宽度不同(A10 / A11, 因为 SNAME 一个
C 是 CHARACTER*10 一个是 CHARACTER*11)。
C
C 根因: FormatCollectorPass 把表存成 {unit_name: {label: fmt}}, 而 lowering 的
C _current_format_labels 只用**单元名**查表。两个文件都有 SCHK1, 于是后收集的
C 覆盖前一个: sblat2.f 的 9999 拿到了 sblat3.f 的 A11。
C
C 修复提交 bce9ca3e 记录的语料实测(转译 sblat2.f + sblat3.f):
C   sblat2.cpp:  3 处 A10(原本 45 处) + 42 处 A11   <- 串了
C   sblat3.cpp: 45 处 A11                            <- 自己是对的
C   A10 被写成 A11 后, %11s 右对齐使 10 字符的名字右移一列 ——
C   正是 edd 门禁 sblat2.out 第 14 行比参考多 1 字节的原因。
C
C 判据(F2018 6.2.5 / 19.4): 语句标签在**可执行程序单元**作用域内有效。两个文件
C 同名的 SCHK1 是两个不同的作用域, 各自的 9999 互不可见。
C
C 为什么两个源文件必须分开: 合并进一个文件就不是同名单元了, 判别力消失。
C 断言只用 HAS 不用 NOT 也是这个原因 —— 两个翻译单元被拼在一起核对, 无法表达
C "a.cpp 里没有". 好在判别力不受影响: A10 只可能来自 a.f, 被污染时它整个消失,
C 所以 HAS A10 就足以抓到。
C CHECK: HAS A10
C CHECK: HAS A11
      SUBROUTINE SCHK1( SNAME )
      CHARACTER*10       SNAME
      WRITE( *, 9999 )SNAME
 9999 FORMAT( ' ', A10, ' PASSED THE COMPUTATIONAL TESTS (', I6, ' CAL',
     $      'LS)' )
      RETURN
      END
