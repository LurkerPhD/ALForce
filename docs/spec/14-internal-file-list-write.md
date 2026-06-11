# Internal File Write (List-Directed)

## Overview

Fortran internal file WRITE with list-directed formatting:
```fortran
character buf*48
write(buf, *) 123
write(buf, *) 1000000, 2000000
```

This writes formatted values into a CHARACTER buffer using the same
list-directed formatting rules as stdout, but the output is stored
in the buffer instead of being printed.

## Implementation

When `fmt == "*"` for internal WRITE, the code generator emits:
```cpp
f2c::sprintf(buf), 123;
```

The `sprintf_list_builder<N>` struct in `runtime/write.h` handles this:
1. `sprintf(fstring<N>& target)` creates a list-directed sprintf builder
2. Each `operator,` formats a value using list-directed rules into a temp buffer
3. The destructor copies the accumulated result to the target fstring

Integer formatting uses `"%12d"` (I12 format, no leading space separator)
to match gfortran's list-directed internal write behavior.

## A Format with Single Characters

For formatted writes like `write(6, "(3a)"), '[', buf, ']'`, the format
spec `(3a)` expands to three `%s` specifiers in printf format. However,
passing a `char` value to `%s` treats it as a pointer and crashes.

The `write_one_fmt` method now detects `char` type and converts `%s` to
`%c` when the value is a single character, preventing the segfault.
