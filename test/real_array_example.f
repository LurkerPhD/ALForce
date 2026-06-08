        PROGRAM DEMO
        INTEGER N3Dmax
        PARAMETER (N3Dmax=25)
        REAL      dmat(1),smat(6,6*2*N3Dmax),dir(3,3),sdir(1)
        ! REAL      smat(6,6*2*N3Dmax)
        EQUIVALENCE (dmat(1),smat(1,1))

        DO I = 1, 6
        DO J = 1, 6*2*N3Dmax
            smat(I, J) = I * 10.0 + J
        END DO
        END DO
        write(6,'(a/,(6e20.12))') ' smat(1,*)=',smat(1,1:36)
        write(6,'(a/,(6e20.12))') ' smat(2,*)=',smat(2,1:36)
        write(6,'(a/,(6e20.12))') ' smat(3,*)=',smat(3,1:36)
        write(6,'(a/,(6e20.12))') ' smat(4,*)=',smat(4,1:36)
        write(6,'(a/,(6e20.12))') ' smat(5,*)=',smat(5,1:36)
        write(6,'(a/,(6e20.12))') ' smat(6,*)=',smat(6,1:36)
        write(6,'(a/,(6e20.12))') ' smat(1:4,10)=',smat(1:4,10)
        write(6,'(a/,(6e20.12))') ' smat(2:4,10)=',smat(2:4,10)
        write(6,'(a/,(6e20.12))') ' smat(1:2,1:36)=',smat(1:2,1:36)
        END
