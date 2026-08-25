! Zero-based module array — mirrors SCONTR's IBIT(0:15) in MYSTRAN.
! This module stays native Fortran in the mixed build (like SCONTR.f03),
! so the C++ side only sees an extern C array without bound info.
MODULE IBIT_MOD
  INTEGER :: IBIT(0:15)
END MODULE IBIT_MOD
