! NEEDS_FIXED_FORMAT
! gap_defined_operator_spelling_is_delimited — a DEC structure-component chain
! whose members are ONE LETTER each (`outer.a.b`) is a member chain, never a
! defined operator.
!
! Source: NASTRAN-95 style legacy code and tests/e2e_single/structure_record.f90,
! where `obj.member` is written with no blanks.  `member` may be a single
! letter, and a dotted run of one-letter names (`r.a.b`) is then written
! exactly like a defined-operator spelling `.A.` glued between two names.
!
! F2018 R1003/R1023 gives a defined operator the shape `. letter ... .` with
! NO blanks inside the name; the blanks AROUND it are what tell the two apart
! lexically, and `obj.member` never has one on either side.  A lexer that
! takes any `.x.` as a defined operator therefore turns `r.a.b` into the
! expression `r .A. b` — which no interface declares — and the unit is
! rejected (or silently mis-read), breaking every such chain in DEC code.
!
! This case exists so that the two readings stay separated: the defined
! operator is covered by gap_defined_operator_dotted_name and its variant,
! the glued member chain by this file.
!
! Fortran:   PASS (compiles & runs; self-check prints OK)
! alforce:   PASS

      program gap_defined_operator_spelling_is_delimited
      implicit none
      structure /inner_st/
        real b
        integer c
      end structure
      structure /outer_st/
        record /inner_st/ a
      end structure
      record /outer_st/ r
      r.a.b = 1.5
      r.a.c = 7
      write(6, '(F5.1,I3)') r.a.b, r.a.c
      if (r.a.c .eq. 7) then
        write(6, '(A)') 'OK'
      else
        write(6, '(A)') 'FAIL'
      end if
      end
