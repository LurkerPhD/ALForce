! INQUIRE(UNFORMATTED=/STREAM=) 必须到达生成码。
!
! Round-26 audit, R26-7 (红)。UNFORMATTED、STREAM、FORMATTED 都是 CHARACTER 值的
! INQUIRE 查询, 但只有 FORMATTED 接了线: 解析器为 FORMATTED 有 formatted_var 项,
! 另两个没有, 于是它们被解析然后丢弃 —— 查询什么都没产生:
!
!     INQUIRE(UNIT=17, UNFORMATTED=uf, STREAM=st, FORMATTED=fm)
!     generated: f2c::inquire(17).formatted(fm.data(), fm.capacity());
!
! uf 和 st 保持原样(测试把它们初始化为哨兵值, 这样"没被赋值"不能侥幸通过)。
!
! 值来自连接本身, 所以单元的 STREAM/FORMATTED 状态决定它们。gfortran 的答案:
!     unformatted unit : UNFORMATTED=YES  STREAM=NO   FORMATTED=NO
!     formatted unit   : UNFORMATTED=NO   STREAM=NO   FORMATTED=YES
!     not connected    : 三个都 UNKNOWN
!
! 与 round-24 F-8(INQUIRE POS=/SIZE= 解析后被丢弃)同类: 链条每一层都漏了同一个
! specifier。
      PROGRAM GAPUFINQ
      CHARACTER(LEN=20) :: UF, ST, FM, U2, S2, F2
      OPEN(UNIT=17, FILE='gapufinq_tmp.dat', FORM='UNFORMATTED', STATUS='REPLACE')
      UF = 'ZZZ'
      ST = 'ZZZ'
      FM = 'ZZZ'
      INQUIRE(UNIT=17, UNFORMATTED=UF, STREAM=ST, FORMATTED=FM)
      PRINT '(5A)', 'uf=', UF, ' st=', ST, ' fm=', FM
      CLOSE(17, STATUS='DELETE')
      ! 未连接: gfortran 三个都答 UNKNOWN。
      U2 = 'ZZZ'
      S2 = 'ZZZ'
      F2 = 'ZZZ'
      INQUIRE(UNIT=19, UNFORMATTED=U2, STREAM=S2, FORMATTED=F2)
      PRINT '(5A)', 'u2=', U2, ' s2=', S2, ' f2=', F2
      END
