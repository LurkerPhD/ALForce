      subroutine ut_proj_point_plane(point,c1)


      real*8 point(3),c1(3)
      real*8 xnorm(3)
      data xnorm /0.0d0, 0.0d0, 0.0d0/
      point=point-xnorm*dot_product(xnorm,point-c1) ! 这里point-c1是一个数组的四则运算，cpp不支持
      return


      end
      program main
      real*8 point(3),c1(3)
      data point /2.0d0, 2.0d0, 2.0d0/
      data c1 /1.0d0, 1.0d0, 1.0d0/

      call ut_proj_point_plane(point,c1)
      write(*,*)point
      end