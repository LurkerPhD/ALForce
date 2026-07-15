"""
runtime_symbols.py — Single source of truth for C++ runtime function names.

All C++ runtime identifiers used during code generation MUST be referenced
through this module rather than as bare string literals. This ensures:
- ABI changes require modification in exactly one place.
- IDE autocompletion catches typos at development time.
- Grep-ability: searching for a symbol finds all usages (not split across
  different string literal forms in different files).
"""


class RuntimeSymbols:
    """Namespace of C++ runtime function/type names emitted by deepf2c.

    Usage:
        from src.codegen.runtime_symbols import RTS
        c_func = RTS.dconjg  # "f2c::dconjg"
    """

    # ── Complex intrinsics ─────────────────────────────────────────
    conjg: str = "f2c::conjg"
    dconjg: str = "f2c::dconjg"
    cmplx_float: str = "f2c::cmplx_float"
    cmplx_double: str = "f2c::cmplx_double"
    f2c_csqrt: str = "f2c::f2c_csqrt"
    f2c_cexp: str = "f2c::f2c_cexp"
    f2c_clog: str = "f2c::f2c_clog"
    f2c_ccos: str = "f2c::f2c_ccos"
    f2c_csin: str = "f2c::f2c_csin"
    aimag: str = "f2c::aimag"
    dimag: str = "f2c::dimag"

    # ── Array intrinsics ───────────────────────────────────────────
    reshape: str = "f2c::reshape"
    sum: str = "f2c::sum"
    product: str = "f2c::product"
    maxval: str = "f2c::maxval"
    minval: str = "f2c::minval"
    maxloc: str = "f2c::maxloc"
    minloc: str = "f2c::minloc"
    size: str = "f2c::size"
    dot_product: str = "f2c::dot_product"
    matmul: str = "f2c::matmul"
    transfer: str = "f2c::transfer"

    # ── Math intrinsics ────────────────────────────────────────────
    sign_real: str = "f2c::sign_real"
    sign_double: str = "f2c::sign_double"
    sign_int: str = "f2c::sign_int"
    dim_real: str = "f2c::dim_real"
    dim_int: str = "f2c::dim_int"
    dim_double: str = "f2c::dim_double"
    mod_int: str = "f2c::mod_int"
    nint: str = "f2c::nint"
    anint: str = "f2c::anint"
    ceiling: str = "f2c::ceiling"
    floor: str = "f2c::floor"

    # ── Bit intrinsics ─────────────────────────────────────────────
    bit_and: str = "f2c::bit_and"
    bit_or: str = "f2c::bit_or"
    bit_xor: str = "f2c::bit_xor"
    bit_not: str = "f2c::bit_not"
    bit_iand: str = "f2c::bit_iand"
    bit_ior: str = "f2c::bit_ior"
    bit_ieor: str = "f2c::bit_ieor"
    btest: str = "f2c::btest"
    ibclr: str = "f2c::ibclr"
    ibset: str = "f2c::ibset"
    ishft: str = "f2c::ishft"

    # ── Type conversion ────────────────────────────────────────────
    real_conv: str = "f2c::real"
    dble: str = "f2c::dble"
    dreal: str = "f2c::dreal"

    # ── String intrinsics ──────────────────────────────────────────
    index_str: str = "f2c::index"
    ichar: str = "f2c::ichar"
    lnblnk: str = "f2c::lnblnk"

    # ── Prefixes (for substring matching on generated code) ────────
    CMPLX_PREFIX: str = "f2c::cmplx_"

    # ── Runtime type names ─────────────────────────────────────────
    f2c_dcomplex: str = "f2c::f2c_dcomplex"
    f2c_dcomplex_bare: str = "f2c_dcomplex"  # Non-namespaced variant used in _local_var_types
    f2c_integer: str = "f2c_integer"
    f2c_real: str = "f2c_real"
    f2c_ptr_int: str = "f2c_ptr_int"

    # ── Other runtime symbols ──────────────────────────────────────
    associated: str = "f2c::associated"
    loc: str = "f2c::loc"
    present_builtin: str = "present_"
    arr_prefix: str = "arr<"  # Substring for detecting f2c::arr / arr_view types
    arr_view_prefix: str = "arr_view<"
    fstring_prefix: str = "f2c::fstring<"

    # ── Platform constants ─────────────────────────────────────────
    REAL8_WIDTH: int = 8


# Singleton instance for convenient import
RTS = RuntimeSymbols()
