include(../../cmake/alforce_test.cmake)

# i8 configs are not applicable to this test (see README.md): the MYSTRAN
# ARPACK sources are i4-only.  Under INT8/REAL8 the Fortran reference
# cannot build (-fdefault-real-8 makes LAPACK la_xisnan's generic
# la_isnan ambiguous; ARPACK_LANCZOS_EIG.f mixes INTEGER kinds), so the
# test must not be registered in i8 builds.
if(INT8)
    alforce_declare_not_applicable(i8)
    return()
endif()

# gap_arpack_lanczos_mij — MYSTRAN ARPACK_LANCZOS_EIG module converted to
# C++ yields ULP-different eigenvectors from the gfortran original, which
# surfaces in the off-diagonal generalized-mass terms (MAXMIJ analysis of
# MYSTRAN subr CALC_GEN_MASS) and in the eigenvalues at 17 significant
# digits.  Source: benchmarks/MYSTRAN/Source/Modules/ARPACK/ARPACK_LANCZOS_EIG.f
# (production deck 103_one_subcase.bdf, LANCZOS mode, 30 DOF).
#
# Layout:
#   app sources (driver.f + ARPACK_LANCZOS_EIG.f + minimal MYSTRAN deps)
#       → converted to C++ (f2c_convert.txt)
#   lapack/ (BLAS + LAPACK reference implementations, Fortran)
#       → NOT converted, linked into BOTH executables so the comparison
#         isolates the ARPACK conversion difference.

set(FORT_SRCS
    PENTIUM_II_KIND.f90 TIMDAT.f90 IOUNT1.f90 SCONTR.f90 CONSTANTS_1.f90
    PARAMS.f90 DEBUG_PARAMETERS.f90 SPARSE_ALG_ARRAYS.f90 MODEL_STUF.f90
    SuperLU_STUF.f90 SPARSE_MATRICES.f90 ARPACK_UTIL.f ARPACK_INFO_MSG.f90
    ARPACK_INFO_MSG_USE_IFs.f90 OURTIM_Interface.f90 MATMULT_SFF_Interface.f90
    ARPACK_INFO_MSG_Interface.f90 LINK_MESSAGE_Interface.f90 ARPACK_LANCZOS_EIG.f
    stubs.f driver.f)
set(LAPACK_SRCS
    lapack/daxpy.f lapack/dcopy.f lapack/ddot.f lapack/dgemv.f lapack/dger.f
    lapack/dnrm2.f90 lapack/dscal.f lapack/dswap.f lapack/dgeqr2.f
    lapack/dlacpy.f lapack/dlae2.f lapack/dlaev2.f lapack/dlanst.f
    lapack/dlapy2.f lapack/dlarf.f lapack/dlarfg.f lapack/dlarf1f.f
    lapack/dlarnv.f lapack/dlartg.f90 lapack/dlaruv.f lapack/dlascl.f
    lapack/dlaset.f lapack/dlasr.f lapack/dlasrt.f lapack/dorm2r.f
    lapack/dsteqr.f lapack/dlamch.f lapack/second_INT_CPU_TIME.f
    lapack/lsame.f lapack/xerbla.f lapack/disnan.f lapack/dlaisnan.f
    lapack/iladlc.f lapack/iladlr.f lapack/dlassq.f90 lapack/la_constants.f90
    lapack/la_xisnan.F90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_arpack_lanczos_mij")

# ── 1) Fortran executable (reference) ───────────────────────────
add_executable(f2c_gap_arpack_lanczos_mij_${FC_COMPILER} ${FORT_SRCS} ${LAPACK_SRCS})
set_target_properties(f2c_gap_arpack_lanczos_mij_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/modules")

# ── 2) Convert (app sources only; f2c_convert.txt controls) ─────
alforce_add_convert(gap_arpack_lanczos_mij ${FORT_SRCS} ${LAPACK_SRCS})

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable: converted app .cpp + Fortran lapack ──────
set(GENERATED_CPP "")
foreach(f ${FORT_SRCS})
    get_filename_component(f_base "${f}" NAME_WE)
    list(APPEND GENERATED_CPP "${GEN_DIR}/${f_base}.cpp")
endforeach()
list(APPEND GENERATED_CPP "${GEN_DIR}/common_blocks.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_arpack_lanczos_mij_cpp ${GENERATED_CPP} ${LAPACK_SRCS})
set_target_properties(f2c_gap_arpack_lanczos_mij_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_arpack_lanczos_mij_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_arpack_lanczos_mij_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

add_dependencies(f2c_gap_arpack_lanczos_mij_cpp f2c_gap_arpack_lanczos_mij_convert)
add_dependencies(all_fortran f2c_gap_arpack_lanczos_mij_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_arpack_lanczos_mij_cpp)

# ── 4) CTest ─────────────────────────────────────────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_arpack_lanczos_mij"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_arpack_lanczos_mij" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_arpack_lanczos_mij" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_arpack_lanczos_mij;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
