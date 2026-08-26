      program gapbsv
c     gap_backspace_eof_no_newline_variant — discriminating test for the
c     BACKSPACE-on-final-newline-less-record fix.
c
c     A file of THREE formatted records whose LAST record has NO trailing
c     newline (written via STREAM I/O, so EOF terminates the final
c     record).  BACKSPACE must follow Fortran semantics:
c       (a) at EOF after reading all records -> rewind to the start of
c           the final newline-less record (re-read it);
c       (b) at a record boundary (start of the final record) -> rewind
c           to the preceding record;
c       (c) at a record boundary with no earlier record -> rewind to
c           the first record.
c     A proxy fix that only handles <= 2 records, or that keys on the
c     absence of a SECOND preceding newline, still rewinds past TWO
c     records here and re-reads the wrong record (GAP FAIL).
      character*80 card
      integer iochk
c     Write the file via several STREAM unformatted writes (each a bare
c     literal or CHAR(10)) so the C++ translation emits byte-exact raw
c     records — a concatenated 'AAA' // CHAR(10) would translate to a
c     std::string and trip a separate (pre-existing) unformatted-write
c     bug that dumps the std::string OBJECT bytes instead of its text.
      open(20, file='gapbsv_data.txt', status='replace',
     &  access='stream', form='unformatted')
      write(20) 'AAA'
      write(20) char(10)
      write(20) 'BBB'
      write(20) char(10)
      write(20) 'CCC'
      close(20)
      open(10, file='gapbsv_data.txt', status='old', form='formatted',
     &  access='sequential', action='read')
c     consume all three records (third read ends at EOF)
      read(10, '(a)', iostat=iochk) card
      write(*, *) '1:', trim(card), ' io=', iochk
      read(10, '(a)', iostat=iochk) card
      write(*, *) '2:', trim(card), ' io=', iochk
      read(10, '(a)', iostat=iochk) card
      write(*, *) '3:', trim(card), ' io=', iochk
c     (a) EOF: BACKSPACE must rewind to the final newline-less record
      backspace(10)
      read(10, '(a)', iostat=iochk) card
      write(*, *) 'a:', trim(card), ' io=', iochk
c     (b) back at EOF; BACKSPACE twice with no READ in between: the
c     second BACKSPACE starts at the boundary at the start of the final
c     record -> must rewind to the preceding record
      backspace(10)
      backspace(10)
      read(10, '(a)', iostat=iochk) card
      write(*, *) 'b:', trim(card), ' io=', iochk
c     (b2) read BBB (position at start of CCC, a record boundary) then
c     BACKSPACE -> must rewind to BBB (not AAA)
      backspace(10)
      read(10, '(a)', iostat=iochk) card
      write(*, *) 'b2:', trim(card), ' io=', iochk
c     (c) back at the CCC boundary after reading BBB again; two
c     BACKSPACEs must land at the start of AAA (boundary walk)
      backspace(10)
      backspace(10)
      read(10, '(a)', iostat=iochk) card
      write(*, *) 'c:', trim(card), ' io=', iochk
      close(10, status='delete')
      end
