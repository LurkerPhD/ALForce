

        CHARACTER*(*) FUNCTION SBUT11 (FORM,NUMBER,NSYMB)
            CHARACTER FORM*(*),NUMBER
            INTEGER NSYMB
            SBUT11 = 'a'
            return
        END

        PROGRAM aaa
        CHARACTER SBUT11*36
        
        CTEMP=SBUT11('E36','1',1)
        END