      PROGRAM GAP_BSEQGP_FMT_REVERT
      INTEGER Z(100)

C     Fill Z with sequential pairs (simulates SEQGP output)
      Z(1) = 5
      Z(2) = 7
      Z(3) = 6
      Z(4) = 2
      Z(5) = 11
      Z(6) = 3
      Z(7) = 12
      Z(8) = 5
      Z(9) = 13
      Z(10) = 12
      Z(11) = 14
      Z(12) = 14
      Z(13) = 15
      Z(14) = 10
      Z(15) = 16
      Z(16) = 6
      Z(17) = 21
      Z(18) = 27
      Z(19) = 22
      Z(20) = 18

C     Test: FORMAT with Hollerith prefix (8HSEQGP) that must be
C     output on EVERY record when the IDO loop spans multiple records.
C     If alforce's format reversion loses the prefix, the second
C     and subsequent records will lack "SEQGP" at the start.
      WRITE(6, 120) (Z(I), I = 1, 20)
  120 FORMAT (8HSEQGP   ,8I8)
      END
