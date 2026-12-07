# gap_module_descriptor_section_bounds — array sections of a USE-imported
# module ALLOCATABLE array, with an elided bound (A(:,:), A(2,:), A(:,3))
# and with both bounds given (A(2,1:2)).
#
# A module allocatable crosses unit boundaries through the native Fortran
# descriptor ABI, so it lowers to f2c::fortran_array — the byte-exact
# descriptor mirror — while a unit-local one lowers to f2c::arr.  The two
# spell an ELIDED section bound DIFFERENTLY, and that difference belongs to
# the container, not to the lowering:
#
#   f2c::arr           resolves an open-bound tag (f2c::sec::all/upto/from),
#                      so lowering leaves the bound empty;
#   f2c::fortran_array keeps its established 0 marker, because its slices
#                      feed other converted units through the native ABI —
#                      the marker is a contract, not a spelling.
#
# Converting "elided bound" to a tag for BOTH containers compiles the local
# case and fails here (fortran_array has no tag overloads), so this case is
# the guard for that half.  Nothing else in the suite covers a module
# descriptor section with an elided bound.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS md.f90 p.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_descriptor_section_bounds")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_descriptor_section_bounds_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_descriptor_section_bounds_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_descriptor_section_bounds_${FC_COMPILER})

# ── 2) Convert target (pipeline — md.f90 + p.f90 → C++) ────────
alforce_add_convert(gap_module_descriptor_section_bounds ${FORT_SRCS})

# ── 3) C++ executable (both converted) ────────────────────────
set(GENERATED_CPP
    "${GEN_DIR}/md.cpp"
    "${GEN_DIR}/p.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_descriptor_section_bounds_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_module_descriptor_section_bounds_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
target_include_directories(f2c_gap_module_descriptor_section_bounds_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_descriptor_section_bounds_cpp PRIVATE m ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_descriptor_section_bounds_cpp
    f2c_gap_module_descriptor_section_bounds_convert)
add_dependencies(all_cpp f2c_gap_module_descriptor_section_bounds_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_descriptor_section_bounds"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_descriptor_section_bounds" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_descriptor_section_bounds" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
