      ! 该例子选自 oracle 官网说明

      SUBROUTINE  sub ( n )
      implicit none
      dimension dummy_integer(3), dummy_integer2(4)
      real dummy_integer, dummy_integer2

      ! case1 先声明 pointer 再声明 pointee
      ! ia 指向了pool, 而a声明为一个2长度的INTEGER数组，
      ! 代表a是从公共区pool的开头开始，往后数2个REAL的长度
      pointer (ia, a(123) ), (dummy_pointer, dummy_pointee)
      INTEGER a
      INTEGER dummy_pointee
      
      ! case2 先声明 pointee 再声明 pointer
      ! ib 指向了 ia + 2*sizeof(i)，而b声明为一个n长度的INTEGER数组，
      ! 代表b是从公共区 pool 后面第3个开始，数n个长度的INTEGER
      INTEGER b(n)
      pointer ( ib, b ) 

      ! case3 先声明 pointer 再声明 pointee，并且pointee是个任意长度数组
      ! ic是从ib的末尾开始数剩下的所有元素
      pointer ( ic, c(*) ) 
      INTEGER c

      integer pool, n,i
      COMMON /some_block_name/ pool(10)
      
      ! 最简单的，blk自己是一个数组，然后pblk指向它，由于pblk指向了0（内存开头）
      POINTER ( pblk, blk(128)) 
      INTEGER blk, word64
      ! pointer ( address, word64 )
      ! DATA address / 64 /

      ! 也就是说 pointer (pointer_name, pointee_name) 中，pointer_name只是做了一个桥梁作用，真正代表目标内存的是 pointee_name
      ! 所以pointee实际是一个内存切片，全程没有内存分配！
      ! 那么，对于cpp来说，所需要的信息是 pointee_name 的类型和尺寸（这里尺寸仅仅是最大尺寸），将pointee_name做成一个类指针类，并按规则进行偏移返回即可
      ! 用维度定义的pointee，需要以下功能：
      ! a. 不做内存管理，只做读写访问；
      ! b. 是一个支持维度和切片的玩意儿；
      ! c. 可以随时改变指向的地址；
      ! 除了c，arr_ref完美符合这个功能（arr析构时有内存管理，不能使用），因此需要增加改变指针的功能 set_ptr(T*)
      ! 思路如下：
      ! 1. 在找到 pointer (pointer_name, pointee_name) 的时候，先不做处理，将 pointer_name 和 pointee_name 存成字典
      ! 2. 所有的fdecl都处理完了之后，找到 pointee_name 的类型 T 和维度 DIM，然后在cpp中定义 arr_ref<T, DIM> pointee_name; T*pointer_name=nullptr;
      ! 3. 当发现 pointer_name = xxx 时，先将右端项处理成对应的指针ptr，cpp对应的语句是： pointer_name = ptr;
      ! 4. 有任何pointer_name出现的语句，在下一行加上一行cpp语句： pointee_name.set_ptr(pointer_name);
      ! 5. cray pointer似乎本身是字节地址，这体现在它的加减上，ia+1的1表示偏移一个字节，而不是根据ia的类型偏移一个INTEGER，因此这里的pointer需要转为char*

      pblk = 0 ! => pblk = 0; blk.set_ptr(pblk);
      ia = LOC( pool ) ! => ia = loc(pool); a.set_ptr(ia);
      write(*,*), (a(i),i=1,2)
      ib = ia + 2*sizeof(i) ! => ib = ia + 2*sizeof(i); b.set_ptr(ib);
      ! write(*,*) b(2:n-1) ! 做切片使用
      write(*,*), (b(i),i=2,n-1)
      ic = ib + n*sizeof(i) ! => ic = ib + n*sizeof(i); c.set_ptr(ic);
      write(*,*), (c(i),i=1,10-n-2)
      end

      program mmm
        implicit none
        integer pool, i

        COMMON /some_block_name/ pool(10)

        do i = 1,10
            pool(i) = i
        enddo

        call sub(4)
        end