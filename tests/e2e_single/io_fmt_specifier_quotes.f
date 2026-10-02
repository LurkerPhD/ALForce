! `FMT=` 里的 `''` 折成 `'`、`''''` 折成一对 —— 折错运行期会把字面量当格式描述符
! 解析并吐乱码。判据是与 gfortran 逐字对拍(两条 FMT= / 位置形式各一对)。
      PROGRAM P
      IMPLICIT NONE
      INTEGER IOUNIT
      IOUNIT = 6
      WRITE( IOUNIT, FMT = '( '' Test ratios:'' )' )
      WRITE( IOUNIT,     '( '' Test ratios:'' )' )
      WRITE( IOUNIT, FMT = '( '' It''''s here'' )' )
      WRITE( IOUNIT,     '( '' It''''s here'' )' )
      END
