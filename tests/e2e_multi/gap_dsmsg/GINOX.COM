C GINOX.COM — second INCLUDE'd PARAMETER set consumed via INCLUDE by subs.f
      PARAMETER  ( NUMFCB=89, NUMSOF=10 )
      COMMON / GINOX / LGINOX, IDSLIM, MDSFCB( 3,NUMFCB ),
     &                 LENSOF( NUMSOF )
