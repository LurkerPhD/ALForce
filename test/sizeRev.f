      program main
      integer icut,md,max_cuts
      real*8 uvect0 sfdamvect1,psfdamvect1
      dimension uvect0(3)
      parameter(max_cuts=10)
      pointer (psfdamvect1,sfdamvect1(3,max_cuts,*))!数组数值接收问题
      uvect0(1:3)=sfdamvect1(1:3,icut,md)
      end