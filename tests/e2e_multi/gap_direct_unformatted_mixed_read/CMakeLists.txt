# gap_direct_unformatted_mixed_read — Fortran 写 + C++ 读 的 DIRECT
# UNFORMATTED 混合路径差距 (NASTRAN mds/dsread)
#
# NASTRAN 场景: POOL 文件 (unit 22) 由 C++ DSOPFF 打开, Fortran DSWRIT
# (TODO) 写入, C++ DSREAD 读回. 本案例复现其核心链:
#   - gapopn.f (alforce 转换): OPEN unit 22 DIRECT UNFORMATTED RECL=64
#   - writ.f  (Fortran 编译): WRITE(22, REC=1..3), 不 CLOSE
#   - rdr.f   (alforce 转换): READ(22, REC=2, IOSTAT=IST)
#
# 纯 Fortran 运行: 读写都走 libgfortran 同一连接 → PASS
# 混合运行:        gapopn/rdr 走 C++ UnitManager (独立 FILE*/fd),
#                  writ 走 gfortran runtime → C++ 读不到 Fortran 缓冲数据

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f gapopn.f writ.f rdr.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_direct_unformatted_mixed_read")
add_executable(f2c_gap_direct_unformatted_mixed_read_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_direct_unformatted_mixed_read_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert targets (pipeline — gapopn.f + rdr.f) ─
alforce_add_convert(gap_direct_unformatted_mixed_read gapopn.f rdr.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (driver.f+writ.f are Fortran, gapopn.cpp+rdr.cpp C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/gapopn.cpp"
    "${GEN_DIR}/rdr.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_direct_unformatted_mixed_read_cpp driver.f writ.f ${GENERATED_CPP})
set_target_properties(f2c_gap_direct_unformatted_mixed_read_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_direct_unformatted_mixed_read_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_direct_unformatted_mixed_read_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_direct_unformatted_mixed_read_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_direct_unformatted_mixed_read_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_direct_unformatted_mixed_read"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_direct_unformatted_mixed_read" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_direct_unformatted_mixed_read" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_direct_unformatted_mixed_read;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
