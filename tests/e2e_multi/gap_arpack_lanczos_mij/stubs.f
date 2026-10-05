! stubs.f — link-only stubs for MYSTRAN/LAPACK routines referenced by
! ARPACK_LANCZOS_EIG but never called by the driver (dsband is not used).
! Signatures match the call sites inside DSBAND so the alforce-generated
! call ABI lines up with the stub symbol.

      subroutine matmult_sff ( mat_a_name, nrows_a, ncols_a, nterm_a,
     &                         sym_a, i_a, j_a, a,
     &                         mat_b_name, nrows_b, ncols_b, b,
     &                         write_sc1, mat_c_name, cons, c )
      character*(*) mat_a_name, mat_b_name, mat_c_name, sym_a, write_sc1
      integer nrows_a, ncols_a, nterm_a, nrows_b, ncols_b
      integer i_a(*), j_a(*)
      real*8 a(*), b(*), c(*), cons
      end

      subroutine fbs_suprlu ( subr_name, mat_name, n, nterm,
     &                        i_a, j_a, a, irec, b, info )
      character*(*) subr_name, mat_name
      integer n, nterm, irec, info
      integer i_a(*), j_a(*)
      real*8 a(*), b(*)
      end

      subroutine sym_mat_decomp_suprlu ( subr_name, mat_name, mat_type,
     &                                   n, nterm, i_a, j_a, a, info )
      character*(*) subr_name, mat_name, mat_type
      integer n, nterm, info
      integer i_a(*), j_a(*)
      real*8 a(*)
      end

      subroutine dgbtrf ( n, m, kl, ku, ab, ldab, ipiv, info )
      integer n, m, kl, ku, ldab, info
      integer ipiv(*)
      real*8 ab(ldab,*)
      end

      subroutine dgbtrs ( trans, n, kl, ku, nrhs, ab, ldab, ipiv,
     &                    b, ldb, info )
      character*(*) trans
      integer n, kl, ku, nrhs, ldab, ldb, info
      integer ipiv(*)
      real*8 ab(ldab,*), b(ldb,*)
      end

      subroutine dpbtrf ( uplo, n, kd, ab, ldab, info )
      character*(*) uplo
      integer n, kd, ldab, info
      real*8 ab(ldab,*)
      end

      subroutine dpbtrs ( uplo, n, kd, nrhs, ab, ldab, b, ldb, info )
      character*(*) uplo
      integer n, kd, nrhs, ldab, ldb, info
      real*8 ab(ldab,*), b(ldb,*)
      end
