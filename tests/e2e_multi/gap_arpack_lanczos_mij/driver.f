! driver.f — minimal ARPACK driver reproducing the MAXMIJ-position ULP gap.
! gap_arpack_lanczos_mij — 来源: benchmarks/MYSTRAN/Source/Modules/ARPACK/ARPACK_LANCZOS_EIG.f
! 生产周期: ARPACK/ARPACK_LANCZOS_EIG.f   失败: DIFF (103_one_subcase.bdf, 2 diffs)
! Fortran:   通过 (编译并运行, exit 0)
! deepf2c:   失败 (MAXMIJ 位置 / 特征值 ULP 级 DIFF)
! Runs the MYSTRAN modified ARPACK (module ARPACK_LANCZOS_EIG) dsaupd/dseupd
! on several deterministic 30x30 symmetric matrices, then reproduces the
! off-diagonal generalized-mass MAXMIJ analysis of MYSTRAN subr
! CALC_GEN_MASS:  MAXMIJ = max_{i>j} | phi_i^T * phi_j |  (theoretically 0,
! numerically ~1e-16).  The eigenvector ULP differences between
! gfortran-compiled ARPACK and the deepf2c-converted C++ ARPACK change which
! term wins MAXMIJ, so the integer (MIJ_ROW, MIJ_COL) differs — the same
! failure shape as production deck 103_one_subcase.bdf (MAXMIJ -5.3E-16 row 3
! vs -6.2E-16 row 2).

      program driver
      use arpack_lanczos_eig
      implicit none

      integer, parameter :: n = 30, nev = 5, ncv = 12
      integer, parameter :: ldv = n, ldz = n
      integer, parameter :: lworkl = ncv*(ncv+8)
      real*8  :: a(n,n)
      real*8  :: v(ldv,ncv), z(ldz,nev), d(nev), resid(n)
      real*8  :: workd(3*n), workl(lworkl)
      real*8  :: tol, sigma, eig_old(n)
      integer :: iparam(11), ipntr(14), iwork(n)
      logical :: select(ncv), rvec
      integer :: ido, info, i, j, k, iter, piters, nev_user
      character :: bmat, which*2
      real*8  :: maxmij, mij, dabs_val
      integer :: mij_row, mij_col, imod, idiag

      bmat = 'I'
      which = 'LM'
      tol = 1.0d-10
      nev_user = nev
      sigma = 0.0d0
      piters = 0

      do imod = 21, 21
         do idiag = 12, 26, 2
            do i = 1, n
               do j = 1, n
                  a(i,j) = 0.0d0
               enddo
            enddo
            do j = 1, n
               do i = 1, j
                  a(i,j) = dble(mod(i*j + i + j, imod) - (imod/2))
                  a(j,i) = a(i,j)
               enddo
            enddo
            do i = 1, n
               a(i,i) = a(i,i) + dble(idiag)
            enddo

            do i = 1, n
               resid(i) = 1.0d0 / dble(n)
            enddo
            ido = 0
            info = 0
            iparam(1) = 1
            iparam(3) = 3000
            iparam(7) = 1
            do i = 1, n
               eig_old(i) = 0.0d0
            enddo
            iter = 0

            do
               call dsaupd(ido, bmat, n, which, nev, tol, resid, ncv,
     &                     v, ldv, iparam, ipntr, workd, workl, lworkl,
     &                     info, nev_user, sigma, eig_old, iter, piters)
               if (ido == 1 .or. ido == -1) then
                  call matvec(n, a, workd(ipntr(1)), workd(ipntr(2)))
               else if (ido == 2) then
                  call dcopy(n, workd(ipntr(1)), 1, workd(ipntr(2)), 1)
               else
                  exit
               endif
            enddo

            if (info /= 0) then
               write(*,'(A,I2,A,I2,A,I3)') 'DSAMAT imod=', imod,
     &            ' idiag=', idiag, ' info=', info
               cycle
            endif

            rvec = .true.
            call dseupd(rvec, 'A', select, d, z, ldz, sigma,
     &                  bmat, n, which, nev, tol, resid, ncv, v, ldv,
     &                  iparam, ipntr, workd, workl, lworkl, info)
            if (info /= 0) then
               write(*,'(A,I2,A,I2,A,I3)') 'DSEUMAT imod=', imod,
     &            ' idiag=', idiag, ' info=', info
               cycle
            endif

            maxmij = 0.0d0
            mij_row = 1
            mij_col = 1
            do j = 1, nev
               do i = 1, j-1
                  mij = 0.0d0
                  do k = 1, n
                     mij = mij + z(k,i)*z(k,j)
                  enddo
                  dabs_val = dabs(mij)
                  if (dabs_val > maxmij) then
                     maxmij = mij
                     mij_row = i
                     mij_col = j
                  endif
               enddo
            enddo
            write(*,'(A,I2,A,I2)') 'MAT imod=', imod, ' idiag=', idiag
            write(*,'(A,ES23.15)') 'MAXMIJ=', maxmij
            write(*,'(A,I2,A,I2)') 'ROW=', mij_row, ' COL=', mij_col
            do j = 1, nev
               write(*,'(2X,I2,ES25.17)') j, d(j)
            enddo
         enddo
      enddo

      end

      subroutine matvec(n, a, x, y)
      implicit none
      integer, intent(in) :: n
      real*8, intent(in)  :: a(n,n), x(n)
      real*8, intent(out) :: y(n)
      integer :: i, j
      do i = 1, n
         y(i) = 0.0d0
      enddo
      do j = 1, n
         do i = 1, n
            y(i) = y(i) + a(i,j)*x(j)
         enddo
      enddo
      end
