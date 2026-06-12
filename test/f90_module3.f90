module my_module
integer,public:: cnt
data cnt/0/

interface adder
module procedure addint
module procedure addreal
module procedure adddouble
end interface

contains

subroutine count1()
    cnt = cnt + 1
    print*, cnt
end

subroutine count2()
    cnt = cnt + 2
    print*, cnt
end

integer function get_cnt()
get_cnt = cnt
end

subroutine addint(a, b)
integer, intent(inout) :: a, b
a = a + b
call count1
print*, get_cnt()
return
end

subroutine addreal(a, b)
real, intent(inout) :: a, b
a = a + b
call count2
print*, get_cnt()
return
end

subroutine adddouble(a, b)
complex(kind=8), intent(inout) :: a, b
a = a + b
call count1
print*, get_cnt()

return
end

end

program main
    use my_module
    implicit none

    integer ia, ib
    real ra, rb
    complex(kind=8) da, db

    ia = 1
    ib = 3
    call adder(ia,ib)
    print*, ia, ib
    ra = 1.4
    rb = 3.4
    call adder(ra,rb)
    print*, ra, rb
    da = (973.322, 0.0)
    db = (213.496, 0.0)
    call adder(da,db)
    print*, da, db

    call count1
    call count2
    call count1

    print*, cnt ! 直接访问变量
    
end  

! struct module_my_module{
!     int cnt;
!     cnt = 0;

!     auto count1=[&](){
!         cnt += 1;
!     }
!     auto count2=[&](){
!         cnt += 2;
!     }

!     void adder(int& a, int b)
!     {
!         a += b;
!         return;
!     }

!     void adder(REAL& a, REAL b)
!     {
!         a += b;
!         return;
!     }

!     void adder(DOUBLE& a, DOUBLE b)
!     {
!         a += b;
!         return;
!     }
! };
! int main()
! {

! }