# gap_slice_view_arr_add_variant — discriminating variant of
# gap_slice_view_arr_add (see mod.f90 header): reversed operand direction,
# all four arithmetic operators, and a rank-1 module-slice + local-slice
# mix (slice_view<T,1> + slice_proxy).  A proxy fix that special-cases only
# the parent case's slice_view+arr<T,1> direction or only operator+ fails
# to compile one of the statements below.
#
# All three files are converted so the mixed-slice expressions reproduce
# in sub.cpp (mod.cpp holds the module array storage, driver.cpp the entry
# point).

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_slice_view_arr_add_variant")

# ── 1) Fortran reference executable ────────────────────────────
add_executable(f2c_gap_slice_view_arr_add_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_slice_view_arr_add_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_slice_view_arr_add_variant_${FC_COMPILER})

# ── 2) Convert target (pipeline — all three files → C++) ────────
alforce_add_convert(gap_slice_view_arr_add_variant mod.f90 sub.f90 driver.f90)

# ── 3) C++ executable (all .cpp) ───────────────────────────────
set(GENERATED_CPP
    "${GEN_DIR}/mod.cpp"
    "${GEN_DIR}/sub.cpp"
    "${GEN_DIR}/driver.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_slice_view_arr_add_variant_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_slice_view_arr_add_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
target_include_directories(f2c_gap_slice_view_arr_add_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_slice_view_arr_add_variant_cpp PRIVATE m ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_slice_view_arr_add_variant_cpp f2c_gap_slice_view_arr_add_variant_convert)
add_dependencies(all_cpp f2c_gap_slice_view_arr_add_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_slice_view_arr_add_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_slice_view_arr_add_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_slice_view_arr_add_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
