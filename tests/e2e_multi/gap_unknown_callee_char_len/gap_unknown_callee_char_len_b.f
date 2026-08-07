c gap_unknown_callee_char_len — companion unit (file B).
c
c Sorts after file A so CallABIClassifierPass leaves gs._current_unit at
c this unit when ForwardDeclPass runs; the stale scope then makes
c gs.get('envv') miss A's local CHARACTER variable (see file A header).
      SUBROUTINE GAP_UNKNOWN_CALLEE_CHAR_LEN_B
      END
