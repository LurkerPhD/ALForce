# gap_allocate_nonunity_lbound_descriptor — ALLOCATE with an explicit non-unity
# lower bound on a MODULE-level allocatable array.
#
# A module variable crosses unit boundaries through the native Fortran
# descriptor ABI, so it lowers to f2c::fortran_array; a unit-local one lowers
# to f2c::arr.  Only f2c::arr had a set_lbound, so the generated code for a
# module array did not compile:
#
#   error: 'struct f2c::fortran_array<f2c_l4, 1>' has no member named
#          'set_lbound'; did you mean '_lbound'?
#
# MYSTRAN reaches this in Source/UTIL/ALLOCATE_SPARSE_ALG:
#   ALLOCATE(LOGICAL_VEC(NROW1:NROW2),STAT=IERR)  (and REAL_VEC)
#
# arr_m.f90 and consumer.f90 are converted to C++; driver.f90 stays native and
# calls consume with NROW1=3 (above the default 1) and NROW1=0 (below it), so
# both a default-1 lower bound misaddresses every element and a lower bound
# moved without the upper one mis-sizes SIZE().

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 consumer.f90 arr_m.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_allocate_nonunity_lbound_descriptor")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_allocate_nonunity_lbound_descriptor_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_allocate_nonunity_lbound_descriptor_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_allocate_nonunity_lbound_descriptor_${FC_COMPILER})

# ── 2) Convert target (pipeline — consumer.f90 + arr_m.f90 → C++) ─
alforce_add_convert(gap_allocate_nonunity_lbound_descriptor ${FORT_SRCS})

# ── 3) C++ executable (driver.f90 native, consumer.cpp + arr_m.cpp C++) ─
# arr_m is compiled into both targets → each writes its own .mod, so the module
# directories MUST differ or ninja reports "multiple rules generate".
set(GENERATED_CPP "${GEN_DIR}/consumer.cpp" "${GEN_DIR}/arr_m.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_allocate_nonunity_lbound_descriptor_cpp
    driver.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_allocate_nonunity_lbound_descriptor_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_allocate_nonunity_lbound_descriptor_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_allocate_nonunity_lbound_descriptor_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_allocate_nonunity_lbound_descriptor_cpp f2c_gap_allocate_nonunity_lbound_descriptor_convert)
add_dependencies(all_cpp f2c_gap_allocate_nonunity_lbound_descriptor_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_allocate_nonunity_lbound_descriptor"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_allocate_nonunity_lbound_descriptor" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_allocate_nonunity_lbound_descriptor" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
