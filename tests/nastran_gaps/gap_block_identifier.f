C gap_block_identifier.f — Minimal test: 'BLOCK' used as array name
C ifort compiles this; deepf2c fails with "Expected BLOCK DATA"
      SUBROUTINE TEST_BLOCK
      INTEGER BLOCK(10)
      BLOCK(1) = 5
      PRINT *, BLOCK(1)
      RETURN
      END
