! 语料里抢占全局表的那一个(LSQ_MYSTRAN.f90:135 的形态)。值取 4, 这样"按名字
! 取到它"直接表现为 f2c_r4 —— 即便它本身可折叠, 也仍是错的宽度。
! 它存在与否就是本目录的判别力: 只有它和 LA_CONSTANTS 的 dp(8)冲突时,
! "按模块键"与"按名字"才分得开。
module LSQ_MYSTRAN
  integer, parameter :: dp = 4
end module LSQ_MYSTRAN
