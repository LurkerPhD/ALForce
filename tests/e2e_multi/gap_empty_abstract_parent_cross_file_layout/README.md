# gap_empty_abstract_parent_cross_file_layout

Cross-file variant of `gap_empty_abstract_parent_layout`: the empty abstract
parent (`mod_base.f90`) and its concrete extension (`mod_param.f90`) live in
SEPARATE source files that are both part of the conversion set, so each file
gets its own generated header (`mod_base.h`, `mod_param.h`).

In the parent test the module source stays outside the conversion set and the
consumer's header mirrors the parent + child structs in one TU, where the
empty-parent zero-size detection works.  In the dftd4 corpus pipeline all
143 sources are converted in one run, so `test_periodic.cpp` includes
`src/dftd4/damping/rational.h`, whose `struct rational_damping_param` embeds
`struct damping_param damping_param;` with no `F2C_NO_UNIQUE_ADDRESS` — C++
pads the empty class to 8 bytes and shifts every real(8) component by 8 bytes
relative to gfortran's record layout (which gives the empty parent 0 bytes).

The C++ executable compiles `conv_use.cpp` (generated) against native Fortran
`mod_base.f90` / `mod_param.f90` / `driver.f90`; the converted consumer
constructs `rational_param` and native `read_param` reads shifted fields
(s6=0, s8=1.0, s9=0.5).
