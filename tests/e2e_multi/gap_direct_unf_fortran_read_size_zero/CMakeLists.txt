# gap_direct_unf_fortran_read_size_zero — C++ 写 + Fortran 读 的 DIRECT
# UNFORMATTED 混合路径差距 (NASTRAN mds/dswrit)
#
# NASTRAN 场景: SOF 文件 (unit 90) 由 C++ DSOPFF 打开, C++ DSWRIT 写入,
# Fortran DSREAD 读回. 本案例复现其核心链:
#   - gapopn.f (alforce 转换): OPEN unit 22 DIRECT UNFORMATTED RECL=64
#     (对应 DSOPFF)
#   - writ.f  (alforce 转换): WRITE(22, REC=1..2) (对应 DSWRIT)
#   - rdr.f   (Fortran 编译): INQUIRE SIZE + READ(22, REC=1, IOSTAT=IS)
#     (对应 DSREAD)
#
# 纯 Fortran 运行: 读写都走 libgfortran 同一连接 → PASS
# 混合运行:        GAPOPN/WRIT 走 C++ UnitManager (独立 FILE*), 注册到
#                  gfortran runtime 的连接视图陈旧 (INQUIRE SIZE=0),
#                  Fortran READ 读不到 C++ 写入的记录 → IOSTAT=5002
#                  (与 NASTRAN 'STATUS= 5002' 逐字一致)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f gapopn.f writ.f rdr.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_direct_unf_fortran_read_size_zero")
add_executable(f2c_gap_direct_unf_fortran_read_size_zero_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_direct_unf_fortran_read_size_zero_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert targets (pipeline — gapopn.f + writ.f) ─
alforce_add_convert(gap_direct_unf_fortran_read_size_zero gapopn.f rdr.f writ.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (driver.f+rdr.f are Fortran, gapopn.cpp+writ.cpp C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/gapopn.cpp"
    "${GEN_DIR}/writ.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_direct_unf_fortran_read_size_zero_cpp driver.f rdr.f ${GENERATED_CPP})
set_target_properties(f2c_gap_direct_unf_fortran_read_size_zero_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_direct_unf_fortran_read_size_zero_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_direct_unf_fortran_read_size_zero_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_direct_unf_fortran_read_size_zero_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_direct_unf_fortran_read_size_zero_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_direct_unf_fortran_read_size_zero"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_direct_unf_fortran_read_size_zero" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_direct_unf_fortran_read_size_zero" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_direct_unf_fortran_read_size_zero;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
