      program prog
      complex cnum_default
      complex(kind=4) cnum_8
      complex(kind=8) cnum_16
      complex(kind=16) cnum_32
      double complex cnum_double1
      doublecomplex cnum_double2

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
      ! 默认长度comple（8字节实部+8字节虚部）
      cnum_default=cmplx(1,2)
      write(6, *) cnum_default
      cnum_default=cmplx(3,4)
      write(6, *) cnum_default

      cnum_default=dcmplx(1,2)
      write(6, *) cnum_default
      cnum_default=dcmplx(3,4)
      write(6, *) cnum_default
      ! ===================================
      ! 32长度comple（16字节实部+16字节虚部）
      cnum_double1=cmplx(1,2)
      write(6, *) cnum_double1
      cnum_double1=cmplx(3,4)
      write(6, *) cnum_double1

      cnum_double1=dcmplx(1,2)
      write(6, *) cnum_double1
      cnum_double1=dcmplx(3,4)
      write(6, *) cnum_double1
      ! ===================================
      ! 32长度comple（16字节实部+16字节虚部）
      cnum_double2=cmplx(1,2)
      write(6, *) cnum_double2
      cnum_double2=cmplx(3,4)
      write(6, *) cnum_double2

      cnum_double2=dcmplx(1,2)
      write(6, *) cnum_double2
      cnum_double2=dcmplx(3,4)
      write(6, *) cnum_double2
      ! ===================================

      end
