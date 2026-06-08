        program iand_example
            
            integer ICODE, IPROC, result
            ICODE = 13
            IPROC = 3
            result = IAND(ICODE,2**IPROC)
            print *, 'IAND(ICODE,2**IPROC) =', result

        end program iand_example