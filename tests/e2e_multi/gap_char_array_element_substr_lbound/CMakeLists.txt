# gap_char_array_element_substr_lbound — a substring of a character-array
# ELEMENT (`ftn(11)(1:4)`) where the array's declared lower bound is not 1.
#
# The read and write emitters spelled the element subscript as a flat
# `[(i) - 1]`, which is right only for a lower bound of 1.  With
# `character(len=80), dimension(11:21)` it addressed element i-10, and any
# index above 11 left the storage (size 11, valid slots 0..10).
#
# NASTRAN-95 declares exactly this in mds/nastran.f90 and decides each file
# unit's name with `ftn(15)(1:4) == 'NONE'`.  The flat subscript read element 5
# — the 'NONE' filler — so every unit kept its default name and T00-00-1A
# printed `(NONE )` where the golden has `(t00001a.ftn15 )`.
#
# sub.f90 is converted; driver.f90 stays native.  The assertions use index 11
# so the pre-fix subscript lands IN bounds (slot 10 = element 21) and the
# failure is deterministic rather than an out-of-bounds read.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_char_array_element_substr_lbound")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_char_array_element_substr_lbound_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_char_array_element_substr_lbound_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_char_array_element_substr_lbound_${FC_COMPILER})

# ── 2) Convert target (pipeline — sub.f90 → C++) ───────────────
alforce_add_convert(gap_char_array_element_substr_lbound ${FORT_SRCS})

# ── 3) C++ executable (driver.f90 native, sub.cpp converted) ───
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_char_array_element_substr_lbound_cpp
    driver.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_char_array_element_substr_lbound_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_char_array_element_substr_lbound_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_char_array_element_substr_lbound_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_char_array_element_substr_lbound_cpp f2c_gap_char_array_element_substr_lbound_convert)
add_dependencies(all_cpp f2c_gap_char_array_element_substr_lbound_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_char_array_element_substr_lbound"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_char_array_element_substr_lbound" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_char_array_element_substr_lbound" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
