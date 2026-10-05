! gap_module_allocate_resize_bare — converted subroutine that USE-imports
! metype / elmtyp / nelgp / etype / type from native modules and ALLOCATEs
! module arrays otm_elfe / txt_elfe.  Mirrors ALLOCATE_CB_ELM_OTM.f90.
!
! alforce's ALLOCATE lowering (stmt_hir._lower_hir_allocate) emits the target
! as a bare identifier:
!   otm_elfe.resize(nrows_mat, nrows_txt);   <- 'otm_elfe' not declared
!   txt_elfe.resize(nrows_txt);              <- 'txt_elfe' not declared
! while every other reference in the same unit (e.g. the store
! ``F2C_ABI_MODULE(gap_out4_mod, otm_elfe)(i,j) = ...``) IS mangled.  The
! ALLOCATE path never consults external_module_var_ref → BUILD_FAIL,
! mirroring ALLOCATE_CB_ELM_OTM.cpp:108,135 (and :178,205,:273,300,:359,386
! for the other OTM/TXT arrays) from native OUTPUT4_MATRICES.f90.
subroutine gap_sub(name_in)
  use gap_cnt_mod, only: metype, nele
  use gap_stuf_mod, only: elmtyp, metype, nelgp, type, etype
  use gap_out4_mod, only: otm_elfe, txt_elfe
  implicit none
  character(len=*) :: name_in
  integer :: i, j, ierr, nrows_mat, nrows_txt
  nrows_mat = 0
  nrows_txt = 0
  do i = 1, metype
    do j = 1, nele
      type = etype(j)
      if (elmtyp(i) == 'BAR') then
        nrows_mat = nrows_mat + 1
        nrows_txt = nrows_txt + 2
      endif
    enddo
  enddo
  allocate (otm_elfe(nrows_mat, nrows_txt), stat=ierr)
  allocate (txt_elfe(nrows_txt), stat=ierr)
  do i = 1, nrows_mat
    do j = 1, nrows_txt
      otm_elfe(i,j) = 0.0d0
    enddo
  enddo
  write(*,'(a,i0)') 'NROWS_MAT=', nrows_mat
end subroutine gap_sub
