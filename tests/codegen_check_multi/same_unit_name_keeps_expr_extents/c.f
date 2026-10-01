C 反向红线: 单元名**不同**时本来就不会共用 scope dict —— 两份都必须正确。
C
C 这是"修复不能靠猜"的对照: 若某个实现改成"只要有两个文件就特殊处理",
C 本份(单元名与 a.f/b.f 都不同)会露出来。它的维度表达式也取不同的(5*K),
C 使 pattern 在混合文本里唯一。
C 推理见 a.f。
C CHECK: HAS 5 * k
      PROGRAM OTHER
      INTEGER K
      PARAMETER ( K = 9 )
      REAL A( 5*K )
      A( 1 ) = 3.0
      END
