! Provenance:
!   - benchmark/035-dftbplus/dftbplus/src/dftbp/common/file.F90
!     (TFileDescr_connectToFile, line 310-311:
!      open(newunit=this%unit, file=file, access=opts%access,
!           action=opts%action, form=opts%form, status=opts%status,
!           position=opts%position, iostat=ioStat_, iomsg=ioMsg_))
!   - build_dftbplus/bisect_logs/176.log (4 timeprop tests FAIL:
!     GNR_kpoint_kick, C60_kick, C60_triplet, graphite_dispersion_pulse;
!     autotest.tag is missing final_energy, final_dipole_moment,
!     final_td_charges[, final_ehrenfest_*] written earlier via mode="a").
!
! Root causes:
!   1. Parser/HIR drops non-single-token ACTION=/POSITION= (and the other
!      5 CHAR_EXPR_IO_SPECS omitted from IoStmtFrame/_build_io_node):
!      - src/alforce/parser/production_machine.py (IoStmtFrame.evolve accepts
!        **_extra and silently drops action_expr/position_expr/...)
!      - src/alforce/parser/statement_kernel.py (_build_io_node omits them)
!      - src/alforce/hir/semantic_builder.py (extract_io_stmt_keyword_specs
!        only handles single-token values, missing opts%action/opts%position).
!      Generated file.cpp emits open().newunit(...).file(...).status(...)
!      .access(...).form(...).iostat(...) without .action() or .position().
!   2. Runtime UnitManager::open_unit (src/alforce/runtime/unit_manager.h:2759)
!      unconditionally chooses fopen mode "w" when ACTION='WRITE', which
!      truncates an existing file to zero bytes before fseek(SEEK_END) for
!      POSITION='APPEND' even when .action() and .position() are emitted.
!
program gap_open_derived_action_position_append
  implicit none

  type :: t_open_options
    character(20) :: access = "sequential"
    character(20) :: action = "write"
    character(20) :: form = "formatted"
    character(20) :: status = "old"
    character(20) :: position = "append"
  end type t_open_options

  type(t_open_options) :: opts
  character(len=*), parameter :: fname = "gap_open_derived_action_pos.tmp"
  character(len=32) :: line1, line2
  integer :: u, ios, ios1, ios2

  ! Seed an existing file with one record.
  open(newunit=u, file=fname, access="sequential", action="write", &
      form="formatted", status="replace", position="rewind", iostat=ios)
  if (ios /= 0) then
    print '(A,I0)', "FAIL seed open ios=", ios
    stop 1
  end if
  write(u, '(A)') "first"
  close(u)

  ! Append a second record using derived-type component specifiers, matching
  ! TFileDescr_connectToFile called with mode="a" after status "oldnew" -> "old".
  opts = t_open_options("sequential", "write", "formatted", "old", "append")
  open(newunit=u, file=fname, access=opts%access, action=opts%action, &
      form=opts%form, status=opts%status, position=opts%position, iostat=ios)
  if (ios /= 0) then
    print '(A,I0)', "FAIL append open ios=", ios
    stop 2
  end if
  write(u, '(A)') "second"
  close(u)

  ! Verify both records are preserved in order, then remove the temp file.
  line1 = ""
  line2 = ""
  ios1 = -1
  ios2 = -1
  open(newunit=u, file=fname, access="sequential", action="read", &
      form="formatted", status="old", position="rewind", iostat=ios)
  if (ios /= 0) then
    print '(A,I0)', "FAIL read open ios=", ios
    stop 3
  end if
  read(u, '(A)', iostat=ios1) line1
  read(u, '(A)', iostat=ios2) line2
  close(u, status="delete")

  if (ios1 == 0 .and. ios2 == 0 .and. &
      trim(line1) == "first" .and. trim(line2) == "second") then
    print '(A)', "PASS"
  else
    print '(A,I0,A,I0,A,A,A,A)', "FAIL ios1=", ios1, " ios2=", ios2, &
        " line1=", trim(line1), " line2=", trim(line2)
  end if
end program gap_open_derived_action_position_append
