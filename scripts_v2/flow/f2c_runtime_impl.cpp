#define F2C_RUNTIME_IMPL
#include "runtime/common.h"

namespace f2c {
template std::string fortran_list_real<9>(double);
template std::string fortran_list_real<17>(double);
template std::string fortran_marker_to_string<float>(const std::string&, const float&);
template std::string fortran_marker_to_string<double>(const std::string&, const double&);
template std::string fortran_marker_to_string<int32_t>(const std::string&, const int32_t&);
template std::string fortran_marker_to_string<int64_t>(const std::string&, const int64_t&);
template std::string fortran_marker_to_string<bool>(const std::string&, const bool&);
template void write_builder::write_one_fmt<float>(const float&);
template void write_builder::write_one_fmt<double>(const double&);
template void write_builder::write_one_fmt<int32_t>(const int32_t&);
template void write_builder::write_one_fmt<int64_t>(const int64_t&);
template void write_builder::write_one_fmt<bool>(const bool&);
}  // namespace f2c
