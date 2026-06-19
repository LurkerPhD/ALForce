      program prog
c     DELIM= specifier: controls delimiter for character constants in list-directed output
c     DELIM='NONE'      - no delimiters (default)
c     DELIM='APOSTROPHE' - single quote delimiters: 'text'
c     DELIM='QUOTE'     - double quote delimiters: "text"

      character*10 str
      str = 'hello'

c     DELIM='NONE' - no quotes around strings
      open(1, file='fable_tmp_delim_test',
     &  form='formatted',
     &  status='unknown',
     &  delim='none')
      write(1, *) str, 42
      close(1)
      open(1, file='fable_tmp_delim_test',
     &  form='formatted',
     &  status='old')
      read(1, '(a)') line
      write(6, '(a,a)') 'NONE: ', line
      close(1)

c     DELIM='APOSTROPHE' - single quotes
      open(1, file='fable_tmp_delim_test',
     &  form='formatted',
     &  status='unknown',
     &  delim='apostrophe')
      write(1, *) str, 42
      close(1)
      open(1, file='fable_tmp_delim_test',
     &  form='formatted',
     &  status='old')
      read(1, '(a)') line
      write(6, '(a,a)') 'APOS: ', line
      close(1)

c     DELIM='QUOTE' - double quotes
      open(1, file='fable_tmp_delim_test',
     &  form='formatted',
     &  status='unknown',
     &  delim='quote')
      write(1, *) str, 42
      close(1)
      open(1, file='fable_tmp_delim_test',
     &  form='formatted',
     &  status='old')
      read(1, '(a)') line
      write(6, '(a,a)') 'QUOTE: ', line
      close(1)
      end
