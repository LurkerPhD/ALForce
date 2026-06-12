
      program tmp
        integer ifunit,num_used
        logical oplog
        character*(8) thename
        inquire(unit=ifunit,opened=oplog,name=thename,number=num_used)
        print *, ifunit
        print *, oplog
        ! print *, thename
        print *, num_used

      end program tmp