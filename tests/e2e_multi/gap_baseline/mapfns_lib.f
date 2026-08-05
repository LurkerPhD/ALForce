      FUNCTION MAPFNS (I)
      INTEGER AND, ANDF, COMPLF, ORF, RSHIFT, XORF
      MAPFNS = 0
      RETURN
      ENTRY AND (I,J)
      AND = IAND(I,J)
      RETURN
      ENTRY ANDF (I,J)
      ANDF = IAND(I,J)
      RETURN
      ENTRY COMPLF (I)
      COMPLF = NOT(I)
      RETURN
      ENTRY LSHIFT (I,J)
      LSHIFT = ISHFT(I,J)
      RETURN
      ENTRY ORF (I,J)
      ORF = IOR (I,J)
      RETURN
      ENTRY RSHIFT (I,J)
      RSHIFT = ISHFT(I,-J)
      RETURN
      ENTRY XORF (I,J)
      XORF = IEOR (I,J)
      RETURN
      END
      
      SUBROUTINE ERRTRC ( NAME, IVAL )
      CHARACTER *(*) NAME
      COMMON / SYSTEM / ISYSBF, NOUT
      WRITE ( NOUT, * ) ' ERRTRC CALLED'
      WRITE ( NOUT, * ) ' NAME=',NAME
      WRITE ( NOUT, * ) ' IVAL=',IVAL
      RETURN
      END