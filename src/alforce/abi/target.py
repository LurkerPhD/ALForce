"""
ABI target descriptor — single source of truth for platform-specific conventions.

Consolidates compiler/OS differences that were previously scattered across
``emitter.py``, ``abi/mangle.py``, and ``abi/calling.py``
(architecture audit M-5).
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import FrozenSet, Tuple


# ── C++ reserved keywords ─────────────────────────────────────────
# Names that must be escaped with trailing ``_`` in generated C++.

CXX_KEYWORDS: FrozenSet[str] = frozenset({
    "alignas", "alignof", "and", "and_eq", "asm", "auto", "bitand",
    "bitor", "bool", "break", "case", "catch", "char", "class", "compl",
    "const", "constexpr", "const_cast", "continue", "decltype", "default",
    "delete", "do", "double", "dynamic_cast", "else", "enum", "explicit",
    "export", "extern", "false", "float", "for", "friend", "goto", "if",
    "inline", "int", "long", "mutable", "namespace", "new", "noexcept",
    "not", "not_eq", "nullptr", "operator", "or", "or_eq", "private",
    "protected", "public", "register", "reinterpret_cast", "return",
    "short", "signed", "sizeof", "static", "static_assert", "static_cast",
    "struct", "switch", "template", "this", "thread_local", "throw",
    "true", "try", "typedef", "typeid", "typename", "union", "unsigned",
    "using", "virtual", "void", "volatile", "wchar_t", "while", "xor",
    "xor_eq", "override", "final", "import", "module", "requires",
    "concept", "consteval", "constinit", "co_await", "co_return",
    "co_yield", "char8_t", "char16_t", "char32_t",
    # Global constants the generated code itself references (the ABI-domain
    # LOGICAL literals defined in the runtime).  A Fortran name that collides
    # with one of these must be escaped, or `F2C_FALSE4` in a generated body
    # would silently resolve to the constant instead of the variable.  Both
    # spellings are listed: Fortran identifiers are case-insensitive and
    # `safe_ident` callers pass either the source spelling (calling.py) or its
    # lowercased form (decl_hir.py / unit_hir.py / equiv_hir.py).
    "F2C_TRUE4", "F2C_TRUE8", "F2C_FALSE4", "F2C_FALSE8",
    "f2c_true4", "f2c_true8", "f2c_false4", "f2c_false8",
})

# ── C standard library global function names ─────────────────────
# Names declared at GLOBAL namespace scope by the C/POSIX library
# headers pulled in via runtime/common.h (directly or transitively:
# <math.h>, <stdlib.h>, <cstdio>, <cstring>, <ctime>, <ctype.h>,
# <sys/stat.h>, <unistd.h> ...).  The literal groups below were verified
# by a compile probe against this exact include chain (glibc 2.39 / g++);
# the <wchar.h>/<wctype.h>/<pthread.h> groups are kept as defensive
# coverage even though they are not currently pulled in.
# Generated code hoists Fortran locals to file scope as ``static``
# (-fno-automatic / SAVE), and e.g.
# ``static f2c_r8 dsqrtl`` collides with ``double dsqrtl(long double)``
# (a TS 18661 narrowing function from <bits/mathcalls-narrow.h>).
# Escape with a trailing ``_`` exactly like C++ keywords.  Names that are
# ALSO Fortran intrinsics (abs/log/sin/cos/...) are kept here as a second
# line of defense: DeclResolutionPass's intrinsic-collision rule escapes
# them for scoped symbols, but paths that only consult ``safe_ident``
# (statement functions, ENTRY dummies, etc.) rely on this set.
#
# The math variants (float/long double/_FloatN) are derived from base
# names below so a new base function is covered automatically; the derived
# set is a superset of what the headers declare (a few conservative extras
# such as dadd/dmul are harmless — they only ever add a ``_`` suffix).
# The literal groups are the compile-verified closure of the include
# chain.  A future hardening could hoist SAVE locals into an anonymous
# namespace instead of the global scope, which would remove the collision
# class entirely; the set above remains the correct fix for now.

# <math.h> — C99 double-precision functions (base names;
# float / long double / _FloatN variants derived below)
_MATH_BASE: FrozenSet[str] = frozenset({
"acos", "acosh", "asin", "asinh", "atan",
"atan2", "atanh", "cbrt", "ceil", "copysign",
"cos", "cosh", "erf", "erfc", "exp",
"exp2", "expm1", "fabs", "fdim", "floor",
"fma", "fmax", "fmin", "fmod", "frexp",
"hypot", "ilogb", "j0", "j1", "jn",
"ldexp", "lgamma", "llrint", "llround", "log",
"log10", "log1p", "log2", "logb", "lrint",
"lround", "modf", "nan", "nearbyint", "nextafter",
"nexttoward", "pow", "remainder", "remquo", "rint",
"round", "scalbln", "scalbn", "sin", "sinh",
"sqrt", "tan", "tanh", "tgamma", "trunc",
"y0", "y1", "yn",
})

# Suffix variants declared by <math.h> for each base name.
_MATH_SUFFIXES: Tuple[str, ...] = ("f", "l", "f32", "f64", "f32x", "f64x", "f128")

# glibc <math.h> extensions / C2X functions following the same
# base+suffix pattern (incl. isinf/isnan which are macros in C++).
_MATH_EXT_BASE: FrozenSet[str] = frozenset({
"canonicalize", "drem", "exp10", "finite", "fmaximum",
"fmaximum_mag", "fmaximum_mag_num", "fmaximum_num", "fmaxmag", "fminimum",
"fminimum_mag", "fminimum_mag_num", "fminimum_num", "fminmag", "fromfp",
"fromfpx", "gamma", "getpayload", "isinf", "isnan",
"llogb", "nextdown", "nextup", "roundeven", "scalb",
"setpayload", "setpayloadsig", "significand", "sincos", "totalorder",
"totalordermag", "ufromfp", "ufromfpx",
})

# TS 18661-1 narrowing functions (glibc <bits/mathcalls-narrow.h>):
# add/div/fma/mul/sqrt/sub narrowed to narrower types.
_NARROW_BASE: FrozenSet[str] = frozenset({
"add", "div", "fma", "mul", "sqrt",
"sub",
})

# lgamma family with the _r suffix (thread-safe variants).
_LIBM_R_SUFFIX: FrozenSet[str] = frozenset({
"lgamma_r", "lgammaf128_r", "lgammaf32_r", "lgammaf32x_r", "lgammaf64_r",
"lgammaf64x_r", "lgammaf_r", "lgammal_r",
})


# ── Literal groups by header (verified against glibc 2.39) ──
_CLIB_CTYPE: FrozenSet[str] = frozenset({
"isalnum", "isalnum_l", "isalpha", "isalpha_l", "isascii",
"isblank", "isblank_l", "iscntrl", "iscntrl_l", "isctype",
"isdigit", "isdigit_l", "isgraph", "isgraph_l", "islower",
"islower_l", "isprint", "isprint_l", "ispunct", "ispunct_l",
"isspace", "isspace_l", "isupper", "isupper_l", "isxdigit",
"isxdigit_l", "toascii", "tolower", "tolower_l", "toupper",
"toupper_l",
})

_CLIB_WCTYPE: FrozenSet[str] = frozenset({
"iswalnum", "iswalnum_l", "iswalpha", "iswalpha_l", "iswblank",
"iswblank_l", "iswcntrl", "iswcntrl_l", "iswctype", "iswctype_l",
"iswdigit", "iswdigit_l", "iswgraph", "iswgraph_l", "iswlower",
"iswlower_l", "iswprint", "iswprint_l", "iswpunct", "iswpunct_l",
"iswspace", "iswspace_l", "iswupper", "iswupper_l", "iswxdigit",
"iswxdigit_l", "towctrans", "towctrans_l", "towlower", "towlower_l",
"towupper", "towupper_l",
})

_CLIB_WCHAR: FrozenSet[str] = frozenset({
"btowc", "mbrlen", "mbrtowc", "mbsinit", "mbsnrtowcs",
"mbsrtowcs", "wcpcpy", "wcpncpy", "wcrtomb", "wcscasecmp",
"wcscasecmp_l", "wcscat", "wcschr", "wcschrnul", "wcscmp",
"wcscoll", "wcscoll_l", "wcscpy", "wcscspn", "wcsdup",
"wcsftime", "wcsftime_l", "wcslcat", "wcslcpy", "wcslen",
"wcsncasecmp", "wcsncasecmp_l", "wcsncat", "wcsncmp", "wcsncpy",
"wcsnlen", "wcsnrtombs", "wcspbrk", "wcsrchr", "wcsrtombs",
"wcsspn", "wcsstr", "wcstod", "wcstod_l", "wcstof",
"wcstof128", "wcstof128_l", "wcstof32", "wcstof32_l", "wcstof32x",
"wcstof32x_l", "wcstof64", "wcstof64_l", "wcstof64x", "wcstof64x_l",
"wcstof_l", "wcstok", "wcstol", "wcstol_l", "wcstold",
"wcstold_l", "wcstoll", "wcstoll_l", "wcstoq", "wcstoul",
"wcstoul_l", "wcstoull", "wcstoull_l", "wcstouq", "wcswcs",
"wcswidth", "wcsxfrm", "wcsxfrm_l", "wctob", "wctrans",
"wctrans_l", "wctype", "wctype_l", "wcwidth", "wmemchr",
"wmemcmp", "wmemcpy", "wmemmove", "wmempcpy", "wmemset",
})

# <cstdio> — stream I/O helpers (incl. the fopencookie callback typedefs,
# which are global-scope typedef names that collide just like functions)
_CLIB_STDIO: FrozenSet[str] = frozenset({
"asprintf", "clearerr", "clearerr_unlocked", "cookie_close_function_t", "cookie_read_function_t",
"cookie_seek_function_t", "cookie_write_function_t", "dprintf", "fclose", "fcloseall",
"fdopen", "feof", "feof_unlocked", "ferror", "ferror_unlocked",
"fflush", "fflush_unlocked", "fgetc", "fgetc_unlocked", "fgetpos",
"fgetpos64", "fgets", "fgets_unlocked", "fgetwc", "fgetwc_unlocked",
"fgetws", "fgetws_unlocked", "fileno", "fileno_unlocked", "flockfile",
"fmemopen", "fopen", "fopen64", "fopencookie", "fprintf",
"fputc", "fputc_unlocked", "fputs", "fputs_unlocked", "fputwc",
"fputwc_unlocked", "fputws", "fputws_unlocked", "fread", "fread_unlocked",
"freopen", "freopen64", "fscanf", "fseek", "fseeko",
"fseeko64", "fsetpos", "fsetpos64", "ftell", "ftello",
"ftello64", "ftrylockfile", "funlockfile", "fwide", "fwprintf",
"fwrite", "fwrite_unlocked", "fwscanf", "getc", "getc_unlocked",
"getchar", "getchar_unlocked", "getdelim", "getline", "gets",
"getw", "getwc", "getwc_unlocked", "getwchar", "getwchar_unlocked",
"obstack_printf", "obstack_vprintf", "open_memstream", "open_wmemstream", "pclose",
"perror", "popen", "printf", "putc", "putc_unlocked",
"putchar", "putchar_unlocked", "puts", "putw", "putwc",
"putwc_unlocked", "putwchar", "putwchar_unlocked", "remove", "rename",
"renameat", "renameat2", "rewind", "scanf", "setbuf",
"setbuffer", "setlinebuf", "setvbuf", "snprintf", "sprintf",
"sscanf", "swprintf", "swscanf", "tempnam", "tmpfile",
"tmpfile64", "tmpnam", "tmpnam_r", "ungetc", "ungetwc",
"vasprintf", "vdprintf", "vfprintf", "vfscanf", "vfwprintf",
"vfwscanf", "vprintf", "vscanf", "vsnprintf", "vsprintf",
"vsscanf", "vswprintf", "vswscanf", "vwprintf", "vwscanf",
"wprintf", "wscanf",
})

_CLIB_STDLIB: FrozenSet[str] = frozenset({
"a64l", "abort", "abs", "aligned_alloc", "alloca",
"arc4random", "arc4random_buf", "arc4random_uniform", "at_quick_exit", "atexit",
"atof", "atoi", "atol", "atoll", "bsearch",
"calloc", "canonicalize_file_name", "clearenv", "div", "drand48",
"drand48_r", "erand48", "erand48_r", "exit", "fcvt",
"fcvt_r", "free", "gcvt", "getenv", "getloadavg",
"getsubopt", "grantpt", "initstate", "initstate_r", "jrand48",
"jrand48_r", "l64a", "labs", "lcong48", "lcong48_r",
"ldiv", "llabs", "lldiv", "lrand48", "lrand48_r",
"malloc", "mblen", "mbstowcs", "mbtowc", "mkdtemp",
"mkostemp", "mkostemp64", "mkostemps", "mkostemps64", "mkstemp",
"mkstemp64", "mkstemps", "mkstemps64", "mktemp", "mrand48",
"mrand48_r", "nrand48", "nrand48_r", "on_exit", "posix_memalign",
"posix_openpt", "ptsname", "ptsname_r", "putenv", "qecvt",
"qecvt_r", "qfcvt", "qfcvt_r", "qgcvt", "qsort",
"qsort_r", "quick_exit", "rand", "rand_r", "random",
"random_r", "realloc", "reallocarray", "realpath", "rpmatch",
"secure_getenv", "seed48", "seed48_r", "setenv", "setstate",
"setstate_r", "srand", "srand48", "srand48_r", "srandom",
"srandom_r", "strfry", "strtod", "strtod_l", "strtof",
"strtof128", "strtof128_l", "strtof32", "strtof32_l", "strtof32x",
"strtof32x_l", "strtof64", "strtof64_l", "strtof64x", "strtof64x_l",
"strtof_l", "strtol", "strtol_l", "strtold", "strtold_l",
"strtoll", "strtoll_l", "strtoq", "strtoul", "strtoul_l",
"strtoull", "strtoull_l", "strtouq", "system", "unlockpt",
"unsetenv", "valloc", "wcstombs", "wctomb",
})

_CLIB_STRING: FrozenSet[str] = frozenset({
"basename", "bcmp", "bcopy", "bzero", "explicit_bzero",
"index", "memccpy", "memchr", "memcmp", "memcpy",
"memfrob", "memmem", "memmove", "mempcpy", "memrchr",
"memset", "rawmemchr", "rindex", "stpcpy", "stpncpy",
"strcasecmp", "strcasecmp_l", "strcasestr", "strcat", "strchr",
"strchrnul", "strcmp", "strcoll", "strcoll_l", "strcpy",
"strcspn", "strdup", "strerror", "strerror_l", "strerror_r",
"strerrordesc_np", "strerrorname_np", "strlcat", "strlcpy", "strlen",
"strncasecmp", "strncasecmp_l", "strncat", "strncmp", "strncpy",
"strndup", "strnlen", "strpbrk", "strrchr", "strsep",
"strsignal", "strspn", "strstr", "strtok", "strtok_r",
"strverscmp", "strxfrm", "strxfrm_l", "swab",
})

_CLIB_TIME: FrozenSet[str] = frozenset({
"asctime", "asctime_r", "clock", "clock_adjtime", "clock_getcpuclockid",
"clock_getres", "clock_gettime", "clock_nanosleep", "clock_settime", "ctime",
"ctime_r", "difftime", "dysize", "gmtime", "gmtime_r",
"localtime", "localtime_r", "mktime", "nanosleep", "strftime",
"strftime_l", "strptime", "strptime_l", "time", "timegm",
"timelocal", "times", "timespec_get", "timespec_getres", "tzset",
})

_CLIB_UNISTD: FrozenSet[str] = frozenset({
"access", "acct", "alarm", "brk", "chdir",
"chown", "chroot", "close", "close_range", "closefrom",
"confstr", "copy_file_range", "crypt", "ctermid", "cuserid",
"daemon", "dup", "dup2", "dup3", "eaccess",
"ecvt", "ecvt_r", "endusershell", "euidaccess", "execl",
"execle", "execlp", "execv", "execve", "execveat",
"execvp", "execvpe", "faccessat", "fchdir", "fchown",
"fchownat", "fdatasync", "fexecve", "ffs", "ffsl",
"ffsll", "fork", "fpathconf", "fsync", "ftruncate",
"ftruncate64", "get_current_dir_name", "getcwd", "getdomainname", "getdtablesize",
"getegid", "getentropy", "geteuid", "getgid", "getgroups",
"gethostid", "gethostname", "getlogin", "getlogin_r", "getopt",
"getpagesize", "getpass", "getpgid", "getpgrp", "getpid",
"getppid", "getpt", "getresgid", "getresuid", "getsid",
"gettid", "getuid", "getusershell", "getwd", "group_member",
"isatty", "lchown", "link", "linkat", "lockf",
"lockf64", "lseek", "lseek64", "nice", "pathconf",
"pause", "pipe", "pipe2", "pread", "pread64",
"profil", "pselect", "pwrite", "pwrite64", "read",
"readlink", "readlinkat", "revoke", "rmdir", "sbrk",
"setdomainname", "setegid", "seteuid", "setgid", "sethostid",
"sethostname", "setlogin", "setns", "setpgid", "setpgrp",
"setregid", "setresgid", "setresuid", "setreuid", "setsid",
"setuid", "setusershell", "sleep", "symlink", "symlinkat",
"sync", "syncfs", "syscall", "sysconf", "tcgetpgrp",
"tcsetpgrp", "truncate", "truncate64", "ttyname", "ttyname_r",
"ttyslot", "ualarm", "unlink", "unlinkat", "usleep",
"vfork", "vhangup", "write",
})

_CLIB_STAT: FrozenSet[str] = frozenset({
"chmod", "fchmod", "fchmodat", "fstat", "fstat64",
"fstatat", "fstatat64", "futimens", "getumask", "lchmod",
"lstat", "lstat64", "mkdir", "mkdirat", "mkfifo",
"mkfifoat", "mknod", "mknodat", "stat", "stat64",
"statx", "umask", "utimensat",
})

_CLIB_PTHREAD: FrozenSet[str] = frozenset({
"pthread_atfork", "pthread_attr_destroy", "pthread_attr_getaffinity_np", "pthread_attr_getdetachstate", "pthread_attr_getguardsize",
"pthread_attr_getinheritsched", "pthread_attr_getschedparam", "pthread_attr_getschedpolicy", "pthread_attr_getscope", "pthread_attr_getsigmask_np",
"pthread_attr_getstack", "pthread_attr_getstackaddr", "pthread_attr_getstacksize", "pthread_attr_init", "pthread_attr_setaffinity_np",
"pthread_attr_setdetachstate", "pthread_attr_setguardsize", "pthread_attr_setinheritsched", "pthread_attr_setschedparam", "pthread_attr_setschedpolicy",
"pthread_attr_setscope", "pthread_attr_setsigmask_np", "pthread_attr_setstack", "pthread_attr_setstackaddr", "pthread_attr_setstacksize",
"pthread_barrier_destroy", "pthread_barrier_init", "pthread_barrier_wait", "pthread_barrierattr_destroy", "pthread_barrierattr_getpshared",
"pthread_barrierattr_init", "pthread_barrierattr_setpshared", "pthread_cancel", "pthread_clockjoin_np", "pthread_cond_broadcast",
"pthread_cond_clockwait", "pthread_cond_destroy", "pthread_cond_init", "pthread_cond_signal", "pthread_cond_timedwait",
"pthread_cond_wait", "pthread_condattr_destroy", "pthread_condattr_getclock", "pthread_condattr_getpshared", "pthread_condattr_init",
"pthread_condattr_setclock", "pthread_condattr_setpshared", "pthread_create", "pthread_detach", "pthread_equal",
"pthread_exit", "pthread_getaffinity_np", "pthread_getattr_default_np", "pthread_getattr_np", "pthread_getconcurrency",
"pthread_getcpuclockid", "pthread_getname_np", "pthread_getschedparam", "pthread_getspecific", "pthread_join",
"pthread_key_create", "pthread_key_delete", "pthread_mutex_clocklock", "pthread_mutex_consistent", "pthread_mutex_consistent_np",
"pthread_mutex_destroy", "pthread_mutex_getprioceiling", "pthread_mutex_init", "pthread_mutex_lock", "pthread_mutex_setprioceiling",
"pthread_mutex_timedlock", "pthread_mutex_trylock", "pthread_mutex_unlock", "pthread_mutexattr_destroy", "pthread_mutexattr_getprioceiling",
"pthread_mutexattr_getprotocol", "pthread_mutexattr_getpshared", "pthread_mutexattr_getrobust", "pthread_mutexattr_getrobust_np", "pthread_mutexattr_gettype",
"pthread_mutexattr_init", "pthread_mutexattr_setprioceiling", "pthread_mutexattr_setprotocol", "pthread_mutexattr_setpshared", "pthread_mutexattr_setrobust",
"pthread_mutexattr_setrobust_np", "pthread_mutexattr_settype", "pthread_once", "pthread_rwlock_clockrdlock", "pthread_rwlock_clockwrlock",
"pthread_rwlock_destroy", "pthread_rwlock_init", "pthread_rwlock_rdlock", "pthread_rwlock_timedrdlock", "pthread_rwlock_timedwrlock",
"pthread_rwlock_tryrdlock", "pthread_rwlock_trywrlock", "pthread_rwlock_unlock", "pthread_rwlock_wrlock", "pthread_rwlockattr_destroy",
"pthread_rwlockattr_getkind_np", "pthread_rwlockattr_getpshared", "pthread_rwlockattr_init", "pthread_rwlockattr_setkind_np", "pthread_rwlockattr_setpshared",
"pthread_self", "pthread_setaffinity_np", "pthread_setattr_default_np", "pthread_setcancelstate", "pthread_setcanceltype",
"pthread_setconcurrency", "pthread_setname_np", "pthread_setschedparam", "pthread_setschedprio", "pthread_setspecific",
"pthread_spin_destroy", "pthread_spin_init", "pthread_spin_lock", "pthread_spin_trylock", "pthread_spin_unlock",
"pthread_testcancel", "pthread_timedjoin_np", "pthread_tryjoin_np", "pthread_yield",
})

# C/POSIX typedef names that collide with file-scope variables
# (e.g. FILE, size_t, time_t, int64_t, pid_t) — verified by the same
# compile probe as the function names above.  Also the stdio stream
# objects stdin/stdout/stderr (extern FILE* in global scope).
_CLIB_TYPES: FrozenSet[str] = frozenset({
"FILE", "blkcnt64_t", "blkcnt_t", "blksize_t", "caddr_t",
"clock_t", "clockid_t", "comparison_fn_t", "daddr_t", "dev_t",
"div_t", "double_t", "error_t", "fd_mask", "float_t",
"fpos64_t", "fpos_t", "fsblkcnt64_t", "fsblkcnt_t", "fsfilcnt64_t",
"fsfilcnt_t", "fsid_t", "gid_t", "id_t", "ino64_t",
"ino_t", "int16_t", "int32_t", "int64_t", "int8_t",
"int_fast16_t", "int_fast32_t", "int_fast64_t", "int_fast8_t", "int_least16_t",
"int_least32_t", "int_least64_t", "int_least8_t", "intmax_t", "intptr_t",
"key_t", "ldiv_t", "lldiv_t", "locale_t", "loff_t",
"mbstate_t", "mode_t", "nlink_t", "nullptr_t", "off64_t",
"off_t", "pid_t", "pthread_attr_t", "pthread_key_t", "pthread_once_t",
"pthread_spinlock_t", "pthread_t", "ptrdiff_t", "quad_t", "sigset_t",
"size_t", "socklen_t", "ssize_t", "stdin", "stderr",
"stdout", "suseconds_t", "time_t", "timer_t", "u_char",
"u_int", "u_int16_t", "u_int32_t", "u_int64_t", "u_int8_t",
"u_long", "u_quad_t", "u_short", "uid_t", "uint",
"uint16_t",
"uint32_t", "uint64_t", "uint8_t", "uint_fast16_t", "uint_fast32_t",
"uint_fast64_t", "uint_fast8_t", "uint_least16_t", "uint_least32_t", "uint_least64_t",
"uint_least8_t", "uintmax_t", "uintptr_t", "ulong", "useconds_t",
"ushort", "va_list", "wctrans_t", "wctype_t", "wint_t",
})

# Remaining libc/POSIX globals (locale/sched/timer/select/signal helpers and
# the strfrom* math-string family) — no single header group dominates.
_CLIB_MISC: FrozenSet[str] = frozenset({
"clone", "duplocale", "freelocale", "getcpu", "getdate", "getdate_r",
"localeconv", "newlocale", "sched_get_priority_max", "sched_get_priority_min", "sched_getaffinity", "sched_getcpu", "sched_getparam",
"sched_getscheduler", "sched_rr_get_interval", "sched_setaffinity", "sched_setparam", "sched_setscheduler",
"sched_yield", "select", "setlocale", "sigabbrev_np", "sigdescr_np",
"splice", "tee", "vmsplice",   # <fcntl.h> Linux syscalls (NASTRAN q4bmgd)
"strfromd", "strfromf", "strfromf128", "strfromf32", "strfromf32x",
"strfromf64", "strfromf64x", "strfroml", "timer_create", "timer_delete",
"timer_getoverrun", "timer_gettime", "timer_settime", "unshare", "uselocale",
})

# ── C preprocessor MACRO names ───────────────────────────────────
# Names the C/POSIX headers define as MACROS in the translation unit that
# includes ``runtime/common.h`` (``assert`` arrives via ``array_v2.h``'s
# ``<cassert>``).  A macro is not a global function, so it is absent from
# ``CLIB_GLOBAL_FUNCTION_NAMES``; but it hijacks an emitted identifier just
# as hard:
#
#   function-like macro → every call form is rewritten.  A Fortran internal
#     procedure named ``assert`` is lowered to a C++ lambda called as
#     ``assert(f2c_arg(...), ..., static_cast<f2c_i4>(N))``, and ``<cassert>``
#     turns that into "macro 'assert' passed 3 arguments, but takes just 1"
#     (measured: 025-fftpack example_complex_transforms.f90).
#   object-like macro   → the bare identifier is substituted (``linux``,
#     ``unix`` from <sys/param.h>-style headers, the ``st_atime``/``si_*``
#     field aliases, ...).
#
# ``#undef`` is not an option: the runtime itself USES the C ``assert`` macro
# (``f2c_ptr_array.h``), so the name has to move on the Fortran side — the
# same trailing-``_`` escape as keywords and libc globals, applied by the one
# name authority (``safe_ident``) that every allocation site routes through
# (invariant 4 of src/AGENTS.md).
#
# Verified by a ``-dM -E`` probe over the exact include chain compiled the
# way the build compiles it (``-std=gnu++17``): the header macros plus the
# two names the GNU dialect predefines as macros (``linux``/``unix``, absent
# under strict ``-std=c++17`` — kept as defensive coverage exactly like the
# non-pulled-in ``<wchar.h>`` groups above).  These are the macro names that
# are legal Fortran identifiers (leading letter, no ``__`` prefix).  Fortran
# names are case-folded before emission and C macros are case-sensitive, so
# the lowercase spellings are the collision set.
#
# Known limit (shared with keyword/libc escaping): the trailing-``_`` escape
# is not injective — a program declaring both ``assert`` and ``assert_`` as
# COMPONENTS of one type maps both to ``assert_``.  Scoped and local names go
# through ``_alloc_unique`` in ``name_export_plan``, which separates them; a
# component pair needs the same name AND its underscore twin in one type,
# which no measured corpus has.
_CLIB_MACRO_NAMES: FrozenSet[str] = frozenset({
"alloca", "assert", "assert_perror", "be16toh", "be32toh", "be64toh",
"htobe16", "htobe32", "htobe64", "htole16", "htole32", "htole64",
"issubnormal", "le16toh", "le32toh", "le64toh", "linux",
"math_errhandling", "offsetof", "pthread_cleanup_pop",
"pthread_cleanup_pop_restore_np", "pthread_cleanup_push",
"pthread_cleanup_push_defer_np", "sa_handler", "sa_sigaction",
"sched_priority", "si_addr", "si_addr_lsb", "si_arch", "si_band",
"si_call_addr", "si_fd", "si_int", "si_lower", "si_overrun", "si_pid",
"si_pkey", "si_ptr", "si_status", "si_stime", "si_syscall", "si_timerid",
"si_uid", "si_upper", "si_utime", "si_value", "sigev_notify_attributes",
"sigev_notify_function", "sigmask", "st_atime", "st_ctime", "st_mtime",
"stderr", "stdin", "stdout", "strdupa", "strndupa", "unix",
"va_arg", "va_copy", "va_end", "va_start",
})

# ── C library TAG / TYPEDEF names (the ``struct <name>`` namespace) ─
# Generated code emits every Fortran derived type as ``struct <name>`` at
# global scope, and that name is looked up in the C **tag/typedef**
# namespace, not among the ordinary identifiers above.  Two kinds of C name
# live there and BOTH reject the definition:
#
#   * a struct/union TAG   → ``redefinition of 'struct file_handle'``
#   * a typedef name       → ``using typedef-name 'size_t' after 'struct'``
#
# so a Fortran type called ``file_handle``, ``timeval``, ``size_t`` or
# ``fd_set`` fails to compile although Fortran reserves none of those names
# (F2018 6.3.2) — the C++ translation of it does.
#
# Verified by the same compile-probe discipline as the function set above:
# every identifier reachable from the chain the generated code itself pulls
# in (``runtime/common.h`` → ``runtime/abi_mangle.h`` → the C/POSIX headers)
# was re-tried as ``struct <id>`` after that include, and this is the set g++
# rejected.  The typedef half is already the curated ``_CLIB_TYPES`` above
# (lowercased: Fortran type names are case-folded before the lookup); the
# literals here are the tags that are not also typedefs, plus the RUNTIME's
# own struct tags (``f2c_c8``/``f2c_c16``/..., ``iostat_var``), which a
# derived type would collide with just as surely.
_CLIB_TAG_NAMES: FrozenSet[str] = frozenset({
"cookie_close_function_t", "cookie_io_functions_t", "cookie_read_function_t",
"cookie_seek_function_t", "cookie_write_function_t", "cpu_set_t",
"drand48_data", "f2c_c16", "f2c_c32", "f2c_c8", "f2c_l4", "f2c_l8",
"f_owner_ex", "fd_set", "file_handle", "flock", "flock64", "iostat_var",
"iovec", "itimerspec", "lconv", "long_double_t", "max_align_t", "open_how",
"pthread_attr_t", "pthread_barrier_t", "pthread_barrierattr_t",
"pthread_cond_t", "pthread_condattr_t", "pthread_mutex_t",
"pthread_mutexattr_t", "pthread_rwlock_t", "pthread_rwlockattr_t",
"random_data", "register_t", "sched_attr", "sched_param", "stat", "stat64",
"statx", "statx_timestamp", "timespec", "timeval", "timex", "tm", "tms",
})

#: Everything a generated ``struct <name>`` collides with: the C library's
#: tags AND its typedefs (``AbiTarget.derived_type_name`` escapes against
#: this).  ``_CLIB_TYPES`` is mixed-case — it escapes ordinary identifiers —
#: while a derived type name arrives lowercased, hence the case fold.
_DERIVED_TYPE_RESERVED: FrozenSet[str] = (
    _CLIB_TAG_NAMES | frozenset(t.lower() for t in _CLIB_TYPES))

CLIB_GLOBAL_FUNCTION_NAMES: FrozenSet[str] = frozenset(
    _MATH_BASE
    | {n + s for n in _MATH_BASE for s in _MATH_SUFFIXES}
    | _MATH_EXT_BASE
    | {n + s for n in _MATH_EXT_BASE for s in _MATH_SUFFIXES}
    | {p + n + s for p in ("f", "d") for n in _NARROW_BASE for s in ("", "l")}
    | {f"f32{n}{s}" for n in _NARROW_BASE for s in ("f128", "f32x", "f64", "f64x")}
    | {f"f32x{n}{s}" for n in _NARROW_BASE for s in ("f128", "f64", "f64x")}
    | {f"f64{n}{s}" for n in _NARROW_BASE for s in ("f128", "f64x")}
    | {f"f64x{n}f128" for n in _NARROW_BASE}
    | _LIBM_R_SUFFIX
    | _CLIB_CTYPE
    | _CLIB_WCTYPE
    | _CLIB_WCHAR
    | _CLIB_STDIO
    | _CLIB_STDLIB
    | _CLIB_STRING
    | _CLIB_TIME
    | _CLIB_UNISTD
    | _CLIB_STAT
    | _CLIB_PTHREAD
    | _CLIB_MISC
    | _CLIB_TYPES
)


@dataclass(frozen=True)
class AbiTarget:
    """Platform-specific ABI conventions for Fortran→C++ translation.

    Immutable — a single instance is created at pipeline startup and
    passed through ``PassContext``.
    """

    # ── Name mangling ──
    name_case: str = "lower"     # "lower" | "upper" | "preserve"
    name_suffix: str = "_"       # gfortran: "_",  ifort/win: ""

    # ── C++ reserved words ──
    keywords: FrozenSet[str] = field(default_factory=lambda: CXX_KEYWORDS)

    # ── Methods ──

    def mangle(self, name: str) -> str:
        """Apply ABI name mangling for a Fortran subroutine.

        gfortran convention: lowercase + ``_`` suffix.
        """
        n = name.lower() if self.name_case == "lower" else (
            name.upper() if self.name_case == "upper" else name)
        return n + self.name_suffix

    def proc_symbol(self, name: str) -> str:
        """C++ source-level symbol expression for a plain (non-module) procedure.

        Returns the macro invocation ``F2C_ABI_PROC(name)``; the runtime header
        ``abi_mangle.h`` expands it to the compiler-specific linker symbol
        (``name_`` for gfortran/ifort on Linux).  This is the emitted-C++ source
        counterpart of ``mangle()``: ``mangle`` yields the final linker symbol
        textually, while generated code delegates the mangling to the
        preprocessor macro so one source compiles for every target compiler.
        """
        return f"F2C_ABI_PROC({name})"

    def source_symbol(self, linker_symbol: str) -> str:
        """Source-level spelling of an already-mangled procedure linker symbol.

        A plan stores the FINAL linker symbol (``mangle()``).  A call site
        spells the macro form instead, so one generated source compiles for
        every target compiler.  Module symbols are already macros and a
        symbol that does not carry this target's suffix passes through.
        """
        if linker_symbol.startswith("F2C_ABI_"):
            return linker_symbol
        suffix = self.name_suffix
        if suffix and linker_symbol.endswith(suffix):
            return self.proc_symbol(linker_symbol[:-len(suffix)])
        return linker_symbol

    def module_symbol(self, module: str, name: str) -> str:
        """C++ source-level symbol expression for a module-contained symbol.

        Returns the macro invocation ``F2C_ABI_MODULE(module, name)``;
        ``abi_mangle.h`` expands it to ``__module_MOD_name`` (gfortran) or
        ``module_mp_name_`` (ifort).
        """
        return f"F2C_ABI_MODULE({module}, {name})"

    def common_symbol(self, block_name: str) -> str:
        """Return the C ABI linker symbol for a named or blank COMMON block."""
        return self.mangle(block_name) if block_name else "__BLNK__"

    def procedure_symbol(self, name: str, mod_name: str = "") -> str:
        """Return the C ABI linker or macro symbol for a Fortran procedure."""
        ea_name = (name or "").lower()
        return self.module_symbol(mod_name, ea_name) if mod_name else self.mangle(ea_name)

    def gfortran_unique_type_string(self, module: str, type_name: str) -> str:
        """Return gfortran's ``get_unique_type_string`` for a module derived type.

        ``<module>_<Type>`` with the type name's first letter capitalised
        (``gfc_dt_upper_string``); gfortran derives both the vtable symbol
        name and the vtable's ``_hash`` field from this one string.
        """
        mod_l = module.lower()
        dt_l = type_name.lower()
        dt_upper = (dt_l[0].upper() + dt_l[1:]) if dt_l else ""
        return f"{mod_l}_{dt_upper}"

    def gfortran_vtab_unique_name(self, module: str, type_name: str) -> str:
        """gfortran's *hashed* unique type string for a module derived type.

        ``get_unique_hashed_string`` in gfortran ``class.cc``: the raw
        ``get_unique_type_string`` value when it fits ``GFC_MAX_SYMBOL_LEN``,
        otherwise its SDBM hash in uppercase hexadecimal.  Both the
        ``__vtab_`` and ``__vtype_`` symbol names are built from this one
        string.
        """
        raw = self.gfortran_unique_type_string(module, type_name)
        _gfc_vtab_max_raw_len = 48  # GFC_MAX_SYMBOL_LEN (63) - 15
        if len(raw) > _gfc_vtab_max_raw_len:
            h = 0
            for ch in raw.encode("ascii"):
                h = ((h << 6) + (h << 16) - h + ch) & 0xFFFFFFFF
            return f"{h % 100000000:X}"
        return raw

    def gfortran_vtab_symbol(self, module: str, type_name: str) -> str:
        """Return the gfortran vtable symbol expression for a module derived type.

        Mirrors ``gfc_find_derived_vtab`` / ``get_unique_hashed_string`` in
        gfortran ``class.cc`` (with ``GFC_MAX_SYMBOL_LEN = 63``).
        """
        mod_l = module.lower()
        hashed = self.gfortran_vtab_unique_name(module, type_name)
        return self.module_symbol(mod_l, f"__vtab_{hashed}")

    def ifort_dyntype_name(self, module: str, type_name: str) -> str:
        """Return the ifort ``_DYNTYPE_PACK`` string for a derived type."""
        if module:
            return f"{module.upper()}#{type_name.upper()}"
        return f"#{type_name.upper()}"

    def program_entry_symbol(self) -> str:
        """The Fortran PROGRAM entry symbol — ``MAIN__`` for every target.

        Native Fortran runtimes call this from the ``main`` they inject at
        link time (ifort's for_main.o, gfortran's libgfortranbegin), so a
        converted PROGRAM must be emitted under this exact C linkage name.
        Unlike procedure names it carries no per-compiler mangling: both
        gfortran and ifort use ``MAIN__``.
        """
        return "MAIN__"

    # ── Symbol-name selection ────────────────────────────────────
    # One authority for "which macro spells this name".  Whether a symbol
    # is module-contained, BIND(C), or a PROGRAM entry is a property of the
    # symbol ALONE — never of the call site, the emitter function, or the
    # reference class that happens to render it.  Every consumer routes
    # through one of the three methods below so the decision cannot drift.
    #
    # They are three methods rather than one because the fallback genuinely
    # differs by symbol KIND: a non-module PROCEDURE is underscore-mangled
    # (``F2C_ABI_PROC(name)``), while a non-module VARIABLE is referenced by
    # its bare name.  Collapsing them would silently change one of the two.

    def call_symbol(self, name: str, module_name: str = "") -> str:
        """Symbol for a CALL to a procedure.

        BIND(C) is absent by construction: a BIND(C) call lowers to a plain
        ``CppFunctionCall`` with the bare C name, never through the
        Fortran ABI call form (see ``call_hir._build_call_expr``).
        """
        if module_name:
            return self.module_symbol(module_name, name)
        return self.proc_symbol(name)

    def declared_symbol(self, name: str, module_name: str = "",
                        is_bind_c: bool = False,
                        is_program: bool = False) -> str:
        """Symbol for a procedure DEFINITION or forward declaration.

        Precedence mirrors the Fortran ABI: a PROGRAM is called by the
        runtime at a fixed entry symbol; a BIND(C) procedure keeps its bare
        C name; a module-contained procedure is module-mangled; anything
        else is underscore-mangled.
        """
        if is_program:
            return self.program_entry_symbol()
        if is_bind_c:
            return name
        return self.call_symbol(name, module_name)

    def global_var_symbol(self, name: str, module_name: str = "") -> str:
        """Symbol for a file-scope global VARIABLE.

        A PUBLIC module variable is defined by the defining module and
        referenced through its module-mangled symbol; every other global
        variable lives at bare file scope in the C++ global namespace and
        must pass through ``safe_ident`` so it cannot collide with C++
        keywords, C/POSIX global functions (e.g. ``fadd`` from ``<cmath>``),
        or runtime header macros.  Variable names are never underscore-mangled
        (that is a procedure convention).
        """
        if module_name:
            return self.module_symbol(module_name, name)
        return self.safe_ident(name)

    def char_len_module_symbol(self, module: str, name: str) -> str:
        """Symbol for a deferred-length ALLOCATABLE CHARACTER module variable.

        gfortran splits such a variable into two linker symbols — the data
        field and a hidden length field — so the descriptor view anchors on
        the length symbol via an ``asm`` label.  The macro (``abi_mangle.h``)
        carries that per-compiler rule; this method keeps the macro name out
        of the emitter, so the module-symbol family stays one authority.
        """
        return f"F2C_ABI_CHAR_LEN_SYM({module}, {name})"

    def safe_ident(self, name: str) -> str:
        """Escape a C++ identifier if it collides with a reserved keyword,
        a C standard library global function name, or a C preprocessor macro
        defined by the runtime's include chain.

        A Fortran name is not reserved by the Fortran standard (F2018 6.3.2),
        but its C++ translation lives in a translation unit that shares the
        global identifier space with the runtime headers: a keyword, a libc
        global and a function-like macro (``assert``) each reject it.  One
        escape rule — trailing ``_`` — for all three, so a declaration and its
        uses cannot disagree.

        Memoized: called tens of millions of times during lowering with a
        small identifier vocabulary, so cache hits dominate.
        """
        if (name in self.keywords
                or name in CLIB_GLOBAL_FUNCTION_NAMES
                or name in _CLIB_MACRO_NAMES):
            return name + "_"
        return name

    def derived_type_name(self, name: str) -> str:
        """The C++ identifier a Fortran derived type is emitted under.

        Every derived type becomes ``struct <name>`` at global scope, so the
        name is resolved in the C **tag/typedef** namespace the generated
        header shares with the runtime's include chain.  A Fortran type called
        ``file_handle``, ``timeval`` or ``size_t`` would then meet the C
        library's own struct TAG or typedef and g++ rejects the definition
        (``redefinition of 'struct file_handle'`` / ``using typedef-name
        'size_t' after 'struct'``) — the Fortran name is free, the C++
        translation of it is not (F2018 6.3.2 does not reserve it).

        This is the ONE place a derived-type name is turned into its C++
        spelling: the struct definition (``type_decl_pass``) and every
        ``TYPE(x)`` reference (``symbol_collector`` / ``ast_to_hir`` /
        ``expr_type_resolution`` / ``type_mapping``) go through it, so a
        declaration and its uses cannot disagree.  The escape is ``safe_ident``
        plus the C tag/typedef namespace — same trailing ``_`` convention,
        one rule.

        Known limit: the escape is not injective across two source names
        (``file_handle`` and ``file_handle_`` both become ``file_handle_``).
        Only a namespace could make it so, and that renames every emitted
        struct; the pair requires a libc-tag name AND its underscore twin in
        one program, which no measured corpus has.
        """
        if name in _DERIVED_TYPE_RESERVED:
            return name + "_"
        return self.safe_ident(name)


# ── Default target (gfortran on Linux) ────────────────────────────

DEFAULT_TARGET = AbiTarget()

