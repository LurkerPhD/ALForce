# str_addends_begin.f — CHARACTER*(*) 参数与字符串拼接 ABI 修复

## 问题

`test/str_addends_begin.f` 包含一个 `CHARACTER*(*)`（假定长度）参数的子例程调用，其中参数是一个字符串拼接表达式：

```fortran
subroutine dbgoutl1(arg1,arg2,arg3)
  integer arg1,arg3
  character*(*) arg2
  print *, arg1
  print *, arg2
  print *, arg3
  end
program tmp
  character*8 bodnum
  integer lbod,numout
  lbod = 2
  bodnum = "abcd"
  call dbgoutl1(numout,'maknet'//'_b'//bodnum(:lbod)//'.debug',0 )
end program tmp
```

生成的 C++ 代码存在两个问题：

1. **隐藏长度参数位置错误**：`CHARACTER*(*)` 参数的隐藏长度参数（`_f2c_len_*`）在函数定义中被直接追加到 `param_strs` 列表中（紧跟在对应 `void*` 参数之后），导致函数定义与前置声明的参数顺序不一致。前置声明正确地将隐藏长度参数放在所有普通参数之后，但定义中将其放在了错误位置，导致 C++ 编译失败（`conflicting declaration of C function`）。

2. **字符串拼接临时变量的数据指针错误**：字符串拼接表达式生成 `auto` 类型的临时变量（实际类型为 `std::string`）。传递给 `CHARACTER*(*)` 参数时使用了 `&_f2c_cat_X`（取 `std::string` 对象的地址），而非正确的 `_f2c_cat_X.data()`（字符数据的地址）。此外，隐藏长度参数使用了 `.capacity()`（可能大于实际字符串长度），应使用 `.size()`。

## 修复方案

### 代码生成器修改 (`generator.py`)

1. **修复隐藏长度参数排序**：在函数定义代码的两个代码路径中，引入 `hidden_len_params` 列表单独收集隐藏长度参数，然后在所有普通参数遍历结束后，将 `hidden_len_params` 追加到 `param_strs` 之后，与前置声明的参数顺序保持一致。

   - 第一个代码路径（第 2317 行附近）：lambda 式子例程定义
   - 第二个代码路径（第 2678 行附近）：非 lambda 式子例程定义

2. **修复字符串拼接临时变量的参数传递**：当字符串拼接表达式传递给 `CHARACTER*(*)` 参数时：
   - 使用 `.data()` 代替 `&`（取 `std::string` 对象的地址），确保传递的是字符数据指针
   - 使用 `.size()` 代替 `.capacity()`，确保隐藏长度为实际字符串内容长度

## 变更文件

| 文件 | 变更内容 |
|------|----------|
| `deepf2c/codegen/generator.py` | 在函数定义中引入 `hidden_len_params` 分离收集；字符串拼接临时变量使用 `.data()`/`.size()` |

## 影响

1. **已修复**：`str_addends_begin` 从 C++ 编译失败修复为可通过编译，字符串拼接和 `CHARACTER*(*)` 参数传递输出正确。
2. **未修复**：`numout` 变量未初始化（Fortran 输出垃圾值 vs C++ 零初始化），属于语言层面差异，无法在运行库/脚本层面解决。
