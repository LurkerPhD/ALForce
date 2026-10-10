! CODEGEN_CHECK
! Every INQUIRE value specifier the source names must reach the emitted
! `f2c::inquire(...)` call as its own sink.
!
! Round-25 audit, F4.  `CppInquireStmt` had no action/position/delim/pad
! field at all, so `_lower_inquire` (a field-by-field constructor) and
! `_emit_inquire` (two literal sink lists) both dropped them:
!
!     INQUIRE(UNIT=17, ACTION=ACT, POSITION=POS, DELIM=DL, PAD=PD)
!     emitted:  f2c::inquire(17);
!     gfortran: ACT="READWRITE" POS="ASIS" DL="NONE" PD="YES"
!     generated: all four empty
!
! The runtime `inquire_unit_builder` already had the access_/sequential_/
! direct_/blank_/formatted_/form_ char-buffer sinks this pattern needs; the
! four were simply never plumbed.  Enumerating ALL NINETEEN value specifiers
! here is the point: a specifier absent from a layer cannot be added to it,
! and one parsed but not carried is silently dropped -- which is how the
! four went missing.
!
! Each pattern is anchored to its own variable name (`.size(size_var`), so a
! match cannot come from an unrelated `.size(` elsewhere in the generated
! text.  The CHARACTER sinks emit `.<name>(<var>.data()` and the
! LOGICAL/INTEGER ones `.<name>(<var>)`; anchoring on `.<sink>(<var`
! matches both.
!
! Textual, not behavioural: tests/e2e_single/inquire_char_specifiers.f90
! already runs the four CHARACTER specifiers and compares their VALUES
! against gfortran; this pins instead that ALL NINETEEN sinks are emitted,
! which a run-and-diff of a single file cannot see.
!
! CHECK: HAS .exist(exist_var
! CHECK: HAS .opened(opened_var
! CHECK: HAS .named(named_var
! CHECK: HAS .number(number_var
! CHECK: HAS .recl(recl_var
! CHECK: HAS .nextrec(nextrec_var
! CHECK: HAS .pos(pos_var
! CHECK: HAS .size(size_var
! CHECK: HAS .name(name_var
! CHECK: HAS .sequential(sequential_var
! CHECK: HAS .direct(direct_var
! CHECK: HAS .access(access_var
! CHECK: HAS .blank(blank_var
! CHECK: HAS .formatted(formatted_var
! CHECK: HAS .form(form_var
! CHECK: HAS .action(action_var
! CHECK: HAS .position(position_var
! CHECK: HAS .delim(delim_var
! CHECK: HAS .pad(pad_var
program gapinqall
  logical :: exist_var, opened_var, named_var
  integer :: number_var, recl_var, nextrec_var, pos_var, size_var
  character(len=20) :: name_var, sequential_var, direct_var, access_var
  character(len=20) :: blank_var, formatted_var, form_var, action_var
  character(len=20) :: position_var, delim_var, pad_var
  open(unit=17, file='d.txt', status='replace')
  inquire(unit=17, exist=exist_var, opened=opened_var, named=named_var, &
          number=number_var, recl=recl_var, nextrec=nextrec_var, &
          pos=pos_var, size=size_var, name=name_var, &
          sequential=sequential_var, direct=direct_var, access=access_var, &
          blank=blank_var, formatted=formatted_var, form=form_var, &
          action=action_var, position=position_var, delim=delim_var, &
          pad=pad_var)
  print *, 'ok'
  close(17, status='delete')
end program
