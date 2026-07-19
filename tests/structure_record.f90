! NEEDS_FIXED_FORMAT
! STRUCTURE/RECORD (DEC extension, similar to TYPE)
! NOTE: This is a DEC/Intel extension, not standard F90
!       But commonly supported by many compilers
      program test_structure
      implicit none

c     DEC STRUCTURE definition
      structure /point_st/
        real x
        real y
        integer id
      end structure

c     DEC RECORD declaration
      record /point_st/ pt, pts(3)
      integer i

c     Nested STRUCTURE
      structure /rect_st/
        record /point_st/ top_left
        record /point_st/ bot_right
      end structure
      record /rect_st/ r

      pt.x = 1.0
      pt.y = 2.0
      pt.id = 42

      write(6, '(2f5.1, i3)') pt.x, pt.y, pt.id

c     Array of records
      do i=1,3
        pts(i).x = real(i)
        pts(i).y = real(i * 10)
        pts(i).id = i * 100
      enddo

      do i=1,3
        write(6, '(2f5.1, i4)') pts(i).x, pts(i).y, pts(i).id
      enddo

      r.top_left.x = 0.0
      r.top_left.y = 10.0
      r.bot_right.x = 10.0
      r.bot_right.y = 0.0
      write(6, '(4f5.1)') r.top_left.x, r.top_left.y,
     &                     r.bot_right.x, r.bot_right.y

      end
