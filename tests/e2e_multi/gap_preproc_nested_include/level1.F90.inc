! level 1 include — itself includes level 2
subroutine msg_level1()
  print *, 'level1 msg'
end subroutine msg_level1

#include "level2.F90.inc"
