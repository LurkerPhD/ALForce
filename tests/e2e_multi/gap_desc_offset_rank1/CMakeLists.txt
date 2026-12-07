# gap_desc_offset_rank1 — gfortran descriptor offset for rank-1 ALLOCATABLE
# Source: MYSTRAN LK2/ALLOCATE_L2_GOA_2 (benchmarks/MYSTRAN/Source/LK2/ALLOCATE_L2_GOA_2.f90)
# Prod cycle: LK2/ALLOCATE_L2_GOA_2  Failure: CRASHED (14 GUYAN/AQ3U2S004 decks)
# Root cause: alforce _resize_impl writes descriptor offset = -(total-1);
# gfortran native ALLOCATE uses offset = -SUM(lbound(k)*stride(k)) (=-1 for
# a rank-1 array, not -(n-1)).  The mismatch shifts direct descriptor element
# access by 2 slots: writes through an explicit-shape dummy (data pointer)
# land in-bounds, but direct reads (data[offset+i]) read out of bounds ->
# garbage row index (IROW=3 > NDOFO=2) in READ_MATRIX_1 -> Fortran runtime
# array-bounds error in MYSTRAN.
#
# my_alloc.f90 (converted to .cpp) allocates module array iarr with the
# wrong offset; fill_via_shape.f90 writes 1..4 through an explicit-shape
# dummy (in-bounds); main.f90 reads back via direct descriptor access
# (shifted by 2) and self-checks.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS main.f90 mod_alloc_arr.f90 my_alloc.f90 fill_via_shape.f90)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_desc_offset_rank1")
add_executable(f2c_gap_desc_offset_rank1_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_desc_offset_rank1_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref"
)

# ── 2) Convert target (pipeline — my_alloc.f90 only) ────────
alforce_add_convert(gap_desc_offset_rank1 my_alloc.f90)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (module + main stay Fortran; my_alloc.cpp is C++) ──
set(GENERATED_CPP "${GEN_DIR}/my_alloc.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_desc_offset_rank1_cpp
    main.f90 mod_alloc_arr.f90 fill_via_shape.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_desc_offset_rank1_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_desc_offset_rank1_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_desc_offset_rank1_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

add_dependencies(all_fortran f2c_gap_desc_offset_rank1_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_desc_offset_rank1_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_desc_offset_rank1"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_desc_offset_rank1" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_desc_offset_rank1" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_desc_offset_rank1;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
