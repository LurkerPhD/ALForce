C Perf micro-benchmark for pointer-array matmul in internal subroutines.
C Provenance: dftbplus/src/dftbp/dftb/hybridxc.F90
C   (addCamHamiltonianNeighbour_real, L1821-2058).
C Rotates (iAt, iNeigh) and (descM, descN) each iteration to prevent
C loop-invariant constant folding of the 4x4 matmul blocks.
      program perf_ptr_array_matmul
      implicit none
      integer, parameter :: dp = kind(1.0d0)
      integer, parameter :: mOrb = 4, nAtom = 4
      real(dp), target :: bufA(mOrb*mOrb), bufB(mOrb*mOrb)
      real(dp), target :: bufP(mOrb*mOrb)
      real(dp), pointer :: pA(:,:), pB(:,:), pP(:,:)
      real(dp), allocatable, target :: H(:,:)
      real(dp) :: gammaTot
      integer :: i, iter, niter, iAt, iNg, m0, n0
      integer :: descM(3), descN(3)
      integer :: iPair(0:nAtom, nAtom)
      real(dp) :: overSparse(nAtom*(nAtom+1)*mOrb*mOrb)
      real(dp) :: tmpDRho(nAtom*mOrb, nAtom*mOrb)

      do i = 1, size(overSparse)
        overSparse(i) = 0.01d0 * mod(i, 17)
      end do
      do i = 1, nAtom*mOrb
        tmpDRho(:, i) = 0.02d0 * mod(i, 13)
      end do
      do iAt = 1, nAtom
        do iNg = 0, nAtom
          iPair(iNg, iAt) = ((iAt - 1) * (nAtom + 1) + iNg)
     &                      * mOrb * mOrb
        end do
      end do
      allocate(H(nAtom*mOrb, nAtom*mOrb), source=0.0d0)
      gammaTot = 0.5d0
      niter = 2000000

      do iter = 1, niter
        iAt = mod(iter, nAtom) + 1
        iNg = mod(iter / nAtom, nAtom + 1)
        m0 = mod(iter, nAtom) * mOrb + 1
        n0 = mod(iter + 1, nAtom) * mOrb + 1
        descM = (/ m0, m0 + mOrb - 1, mOrb /)
        descN = (/ n0, n0 + mOrb - 1, mOrb /)
        call copyOverlapBlock(iAt, iNg, mOrb, mOrb, bufA, pA)
        call transposeBlock(pA, bufB, pB)
        call copyDensityBlock(descM, descN, bufP, pP)
        call updateHamiltonianBlock(descM, descN, pA, pB, pP)
      end do
      print '(F16.4)', sum(H)
      contains

      subroutine copyOverlapBlock(iAt, iNg, nAt, nNg,
     &                            localBlock, pLocalBlock)
        integer, intent(in) :: iAt, iNg, nAt, nNg
        real(dp), dimension(:), target, intent(inout) :: localBlock
        real(dp), dimension(:,:), pointer, intent(out) :: pLocalBlock
        integer :: ind
        ind = iPair(iNg, iAt) + 1
        localBlock(1:nNg*nAt) = overSparse(ind:ind+nNg*nAt-1)
        pLocalBlock(1:nNg, 1:nAt) => localBlock(1:nNg*nAt)
      end subroutine copyOverlapBlock

      subroutine copyDensityBlock(desc1, desc2,
     &                            localBlock, pLocalBlock)
        integer, intent(in) :: desc1(3), desc2(3)
        real(dp), dimension(:), target, intent(out) :: localBlock
        real(dp), dimension(:,:), pointer, intent(out) :: pLocalBlock
        pLocalBlock(1:desc1(3), 1:desc2(3)) =>
     &      localBlock(1:desc1(3)*desc2(3))
        pLocalBlock(:,:) =
     &      tmpDRho(desc1(1):desc1(2), desc2(1):desc2(2))
      end subroutine copyDensityBlock

      subroutine transposeBlock(orig, localBlock, pLocalBlock)
        real(dp), intent(in) :: orig(:,:)
        real(dp), dimension(:), target, intent(out) :: localBlock
        real(dp), dimension(:,:), pointer, intent(out) :: pLocalBlock
        pLocalBlock(1:size(orig,2), 1:size(orig,1)) =>
     &      localBlock(1:size(orig))
        pLocalBlock = transpose(orig)
      end subroutine transposeBlock

      subroutine updateHamiltonianBlock(dM, dN, pSma, pSbn, pPab)
        integer, intent(in) :: dM(3), dN(3)
        real(dp), dimension(:,:), pointer, intent(in) :: pSma, pSbn
        real(dp), dimension(:,:), pointer, intent(in) :: pPab
        real(dp), dimension(:,:), pointer :: pHmn
        pHmn => H(dM(1):dM(2), dN(1):dN(2))
        pHmn(:,:) = pHmn - gammaTot * matmul(matmul(pSma, pPab), pSbn)
      end subroutine updateHamiltonianBlock
      end program perf_ptr_array_matmul
