      program prog
      complex*8 cnum_8
      complex*16 cnum_16
      complex*32 cnum_32
    !   complex cnum_default
    !   double complex cnum_double1
    !   doublecomplex cnum_double2

      ! ===================================
      ! 8字节长度comple（4字节实部+4字节虚部）
      cnum_8=cmplx(1,2)
      write(6, *) cnum_8
      cnum_8=cmplx(3,4)
      write(6, *) cnum_8

      cnum_8=dcmplx(1,2)
      write(6, *) cnum_8
      cnum_8=dcmplx(3,4)
      write(6, *) cnum_8
      ! ===================================
      ! 16字节长度comple（8字节实部+8字节虚部）
      cnum_16=cmplx(1,2)
      write(6, *) cnum_16
      cnum_16=cmplx(3,4)
      write(6, *) cnum_16

      cnum_16=dcmplx(1,2)
      write(6, *) cnum_16
      cnum_16=dcmplx(3,4)
      write(6, *) cnum_16
      ! ===================================
      ! 32字节长度comple（16字节实部+16字节虚部）
      cnum_32=cmplx(1,2)
      write(6, *) cnum_32
      cnum_32=cmplx(3,4)
      write(6, *) cnum_32

      cnum_32=dcmplx(1,2)
      write(6, *) cnum_32
      cnum_32=dcmplx(3,4)
      write(6, *) cnum_32
      ! ===================================

      end
