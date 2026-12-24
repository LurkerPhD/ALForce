"""Pure constant-folding helpers for compile-time array expressions and intrinsics."""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from itertools import product
import math
import struct

from alforce.abi.names import default_real_type_name
from alforce.hir.semantic_values import (
    ConstArrayValue,
    DefaultKind,
    ExplicitCharacterLength,
    ExplicitKind,
    IntegerLiteral,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    ScalarConstValue,
    SemanticConstValue,
)
from alforce.kind_defaults import (
    _MODEL_BY_TYPE,
    EXTENDED_REAL_CTX,
    to_extended_real,
)

ScalarUnaryFn = Callable[[str, ScalarConstValue], ScalarConstValue | None]
ScalarBinaryFn = Callable[[str, ScalarConstValue, ScalarConstValue], ScalarConstValue | None]
MAX_CONST_ARRAY_ELEMENTS = 1_000_000


def _prod(dims: tuple[int, ...]) -> int:
    total = 1
    for d in dims:
        if d <= 0:
            return 0
        total *= d
    return total


def _col_major_strides(shape: tuple[int, ...]) -> tuple[int, ...]:
    strides: list[int] = []
    acc = 1
    for d in shape:
        strides.append(acc)
        acc *= max(0, d)
    return tuple(strides)


def coerce_scalar_to_type(
    val: ScalarConstValue,
    target_type: IntrinsicTypeExpr,
) -> ScalarConstValue | None:
    """Convert a folded scalar constant to *target_type* following Fortran conversion rules."""
    cat = target_type.category
    if cat is IntrinsicCategory.INTEGER:
        if isinstance(val, bool) or not isinstance(val, (int, float, Decimal, complex)):
            return None
        sr = val.real if isinstance(val, complex) else val
        if isinstance(sr, Decimal) and not sr.is_finite():
            return None
        if isinstance(sr, float) and not math.isfinite(sr):
            return None
        return int(sr)
    if cat is IntrinsicCategory.REAL:
        if isinstance(val, bool) or not isinstance(val, (int, float, Decimal, complex)):
            return None
        sr = val.real if isinstance(val, complex) else val
        kw = (
            target_type.kind.expression.value
            if isinstance(target_type.kind, ExplicitKind) and isinstance(target_type.kind.expression, IntegerLiteral)
            else None
        )
        if kw is not None and kw >= 16:
            return to_extended_real(sr)
        try:
            fval = float(sr)
        except OverflowError:
            return None
        return fval if math.isfinite(fval) else None
    if cat is IntrinsicCategory.COMPLEX:
        if isinstance(val, bool) or not isinstance(val, (int, float, Decimal, complex)):
            return None
        try:
            return complex(val)
        except OverflowError:
            return None
    if cat is IntrinsicCategory.LOGICAL:
        if not isinstance(val, bool):
            return None
        return val
    if cat is IntrinsicCategory.CHARACTER:
        if not isinstance(val, str):
            return None
        if (
            isinstance(target_type.character_length, ExplicitCharacterLength)
            and isinstance(target_type.character_length.expression, IntegerLiteral)
        ):
            clen = max(0, target_type.character_length.expression.value)
            return val.ljust(clen)[:clen]
        return val
    return None


def coerce_const_for_decl(
    val: SemanticConstValue,
    target_type: IntrinsicTypeExpr,
    shape: tuple[int, ...] | None,
    lower_bounds: tuple[int, ...] = (),
) -> SemanticConstValue | None:
    """Coerce a folded constant initializer to match a declaration's type and explicit shape."""
    if shape is None:
        if isinstance(val, ConstArrayValue):
            return None
        return coerce_scalar_to_type(val, target_type)
    lbs = lower_bounds if len(lower_bounds) == len(shape) else (1,) * len(shape)
    total = _prod(shape)
    if not isinstance(val, ConstArrayValue):
        elem = coerce_scalar_to_type(val, target_type)
        if elem is None:
            return None
        return ConstArrayValue(shape=shape, elements=(elem,) * total, lower_bounds=lbs)
    if val.shape != shape or len(val.elements) != total:
        return None
    elems: list[ScalarConstValue] = []
    for item in val.elements:
        conv = coerce_scalar_to_type(item, target_type)
        if conv is None:
            return None
        elems.append(conv)
    if (
        target_type.category is IntrinsicCategory.CHARACTER
        and not isinstance(target_type.character_length, ExplicitCharacterLength)
        and elems
        and all(isinstance(e, str) for e in elems)
    ):
        max_len = max(len(str(e)) for e in elems)
        elems = [str(e).ljust(max_len)[:max_len] for e in elems]
    return ConstArrayValue(shape=shape, elements=tuple(elems), lower_bounds=lbs)


def default_scalar_for_type(texpr: IntrinsicTypeExpr) -> ScalarConstValue:
    """Return Fortran default scalar value (zero, false, blanks) for *texpr*."""
    if texpr.category is IntrinsicCategory.INTEGER:
        return 0
    if texpr.category is IntrinsicCategory.REAL:
        if (
            isinstance(texpr.kind, ExplicitKind)
            and isinstance(texpr.kind.expression, IntegerLiteral)
            and texpr.kind.expression.value >= 16
        ):
            return Decimal(0)
        return 0.0
    if texpr.category is IntrinsicCategory.COMPLEX:
        return 0j
    if texpr.category is IntrinsicCategory.LOGICAL:
        return False
    if (
        isinstance(texpr.character_length, ExplicitCharacterLength)
        and isinstance(texpr.character_length.expression, IntegerLiteral)
    ):
        return " " * max(0, texpr.character_length.expression.value)
    return " "


def infer_const_array_element_type(
    arr: ConstArrayValue,
    *,
    kind_override: IntrinsicTypeExpr | None = None,
) -> IntrinsicTypeExpr | None:
    """Infer an IntrinsicTypeExpr from a folded ConstArrayValue's elements."""
    if kind_override is not None:
        return kind_override
    if not arr.elements:
        return None
    first = arr.elements[0]
    if isinstance(first, bool):
        return IntrinsicTypeExpr(IntrinsicCategory.LOGICAL, DefaultKind(), _no_char_len())
    if isinstance(first, int):
        return IntrinsicTypeExpr(IntrinsicCategory.INTEGER, DefaultKind(), _no_char_len())
    if isinstance(first, Decimal):
        return IntrinsicTypeExpr(
            IntrinsicCategory.REAL,
            ExplicitKind(IntegerLiteral(16, DefaultKind())),
            _no_char_len(),
        )
    if isinstance(first, float):
        return IntrinsicTypeExpr(IntrinsicCategory.REAL, DefaultKind(), _no_char_len())
    if isinstance(first, complex):
        return IntrinsicTypeExpr(IntrinsicCategory.COMPLEX, DefaultKind(), _no_char_len())
    max_len = max(len(str(e)) for e in arr.elements)
    return IntrinsicTypeExpr(
        IntrinsicCategory.CHARACTER,
        ExplicitKind(IntegerLiteral(1, DefaultKind())),
        ExplicitCharacterLength(IntegerLiteral(max_len, DefaultKind())),
    )


def _no_char_len() -> ExplicitCharacterLength:
    return ExplicitCharacterLength(IntegerLiteral(0, DefaultKind()))


def apply_unary_semantic_const(
    op: str,
    val: SemanticConstValue,
    scalar_unary: ScalarUnaryFn,
) -> SemanticConstValue | None:
    """Apply unary *op* to a scalar or element-wise to a ConstArrayValue."""
    if not isinstance(val, ConstArrayValue):
        return scalar_unary(op, val)
    out: list[ScalarConstValue] = []
    for item in val.elements:
        res = scalar_unary(op, item)
        if res is None:
            return None
        out.append(res)
    return ConstArrayValue(shape=val.shape, elements=tuple(out), lower_bounds=(1,) * len(val.shape))


def apply_binary_semantic_const(
    op: str,
    lv: SemanticConstValue,
    rv: SemanticConstValue,
    scalar_binary: ScalarBinaryFn,
) -> SemanticConstValue | None:
    """Apply binary *op* across two scalars, two conformable arrays, or scalar/array broadcast."""
    if not isinstance(lv, ConstArrayValue) and not isinstance(rv, ConstArrayValue):
        return scalar_binary(op, lv, rv)
    if isinstance(lv, ConstArrayValue) and isinstance(rv, ConstArrayValue):
        if lv.shape != rv.shape or len(lv.elements) != len(rv.elements):
            return None
        out_both: list[ScalarConstValue] = []
        for le, re in zip(lv.elements, rv.elements):
            res = scalar_binary(op, le, re)
            if res is None:
                return None
            out_both.append(res)
        return ConstArrayValue(
            shape=lv.shape,
            elements=tuple(out_both),
            lower_bounds=(1,) * len(lv.shape),
        )
    if isinstance(lv, ConstArrayValue):
        assert not isinstance(rv, ConstArrayValue)
        out_l: list[ScalarConstValue] = []
        for le in lv.elements:
            res = scalar_binary(op, le, rv)
            if res is None:
                return None
            out_l.append(res)
        return ConstArrayValue(
            shape=lv.shape,
            elements=tuple(out_l),
            lower_bounds=(1,) * len(lv.shape),
        )
    assert isinstance(rv, ConstArrayValue) and not isinstance(lv, ConstArrayValue)
    out_r: list[ScalarConstValue] = []
    for re in rv.elements:
        res = scalar_binary(op, lv, re)
        if res is None:
            return None
        out_r.append(res)
    return ConstArrayValue(
        shape=rv.shape,
        elements=tuple(out_r),
        lower_bounds=(1,) * len(rv.shape),
    )


def resolve_array_subscript_indices(
    shape: tuple[int, ...],
    lower_bounds: tuple[int, ...],
    specs: tuple[int | ConstArrayValue | tuple[int | None, int | None, int | None], ...],
) -> int | tuple[tuple[int, ...], tuple[int, ...]] | None:
    """Resolve Fortran subscripts/triplets/vector subscripts to flat element positions.

    Returns a single flat index ``int`` for scalar element access,
    ``(section_shape, flat_indices)`` for an array section, or ``None`` if invalid
    or out of bounds.
    """
    rank = len(shape)
    if len(specs) != rank:
        return None
    lbs = lower_bounds if len(lower_bounds) == rank else (1,) * rank
    ubs = tuple(lb + ext - 1 for lb, ext in zip(lbs, shape))
    strides = _col_major_strides(shape)

    if all(isinstance(sp, int) and not isinstance(sp, bool) for sp in specs):
        flat = 0
        for dim_i, sp in enumerate(specs):
            assert isinstance(sp, int)
            if shape[dim_i] <= 0 or not (lbs[dim_i] <= sp <= ubs[dim_i]):
                return None
            flat += (sp - lbs[dim_i]) * strides[dim_i]
        return flat

    per_dim: list[list[int]] = []
    out_shape: list[int] = []
    for dim_i, sp in enumerate(specs):
        lb, ub, ext = lbs[dim_i], ubs[dim_i], shape[dim_i]
        if isinstance(sp, int) and not isinstance(sp, bool):
            if ext <= 0 or not (lb <= sp <= ub):
                return None
            per_dim.append([sp - lb])
        elif isinstance(sp, ConstArrayValue):
            if len(sp.shape) != 1:
                return None
            offsets: list[int] = []
            for v in sp.elements:
                if not isinstance(v, int) or isinstance(v, bool) or ext <= 0 or not (lb <= v <= ub):
                    return None
                offsets.append(v - lb)
            per_dim.append(offsets)
            out_shape.append(len(offsets))
        elif isinstance(sp, tuple) and len(sp) == 3:
            raw_lo, raw_hi, raw_step = sp
            step = 1 if raw_step is None else raw_step
            if step == 0:
                return None
            if ext <= 0:
                chosen: list[int] = []
            else:
                lo = (lb if step > 0 else ub) if raw_lo is None else raw_lo
                hi = (ub if step > 0 else lb) if raw_hi is None else raw_hi
                if (step > 0 and lo > hi) or (step < 0 and lo < hi):
                    chosen = []
                else:
                    seq = list(range(lo, hi + (1 if step > 0 else -1), step))
                    if any(not (lb <= x <= ub) for x in seq):
                        return None
                    chosen = [x - lb for x in seq]
            per_dim.append(chosen)
            out_shape.append(len(chosen))
        else:
            return None

    if not out_shape:
        return None
    flat_indices = tuple(
        sum(c * st for c, st in zip(reversed(rev_coord), strides))
        for rev_coord in product(*reversed(per_dim))
    )
    return (tuple(out_shape), flat_indices)


def eval_const_array_subscript(
    arr: ConstArrayValue,
    specs: tuple[int | ConstArrayValue | tuple[int | None, int | None, int | None], ...],
) -> SemanticConstValue | None:
    """Index or slice a ConstArrayValue using scalar ints, rank-1 int vectors, or triplets."""
    resolved = resolve_array_subscript_indices(arr.shape, arr.lower_bounds, specs)
    if resolved is None:
        return None
    if isinstance(resolved, int):
        return arr.elements[resolved]
    shp, flat_indices = resolved
    return ConstArrayValue(
        shape=shp,
        elements=tuple(arr.elements[idx] for idx in flat_indices),
        lower_bounds=(1,) * len(shp),
    )


def eval_reshape_const(
    source: ConstArrayValue,
    shape_arr: ConstArrayValue,
    pad_arr: ConstArrayValue | None,
    order_arr: ConstArrayValue | None,
) -> ConstArrayValue | None:
    """Fold Fortran RESHAPE(SOURCE, SHAPE[, PAD, ORDER])."""
    if len(shape_arr.shape) != 1 or not (1 <= len(shape_arr.elements) <= 7):
        return None
    out_dims: list[int] = []
    for item in shape_arr.elements:
        if not isinstance(item, int) or isinstance(item, bool) or item < 0:
            return None
        out_dims.append(item)
    shp = tuple(out_dims)
    total = _prod(shp)
    if total > MAX_CONST_ARRAY_ELEMENTS:
        return None
    pool = list(source.elements)
    if len(pool) < total:
        if pad_arr is None or not pad_arr.elements:
            return None
        pad_len = len(pad_arr.elements)
        needed = total - len(pool)
        pool.extend(pad_arr.elements[idx % pad_len] for idx in range(needed))
    flat_src = pool[:total]
    if order_arr is None:
        return ConstArrayValue(shape=shp, elements=tuple(flat_src), lower_bounds=(1,) * len(shp))

    if len(order_arr.shape) != 1 or len(order_arr.elements) != len(shp):
        return None
    perm: list[int] = []
    for item in order_arr.elements:
        if not isinstance(item, int) or isinstance(item, bool):
            return None
        perm.append(item - 1)
    if sorted(perm) != list(range(len(shp))):
        return None
    strides = _col_major_strides(shp)
    out: list[ScalarConstValue | None] = [None] * total
    if total == 0:
        return ConstArrayValue(shape=shp, elements=(), lower_bounds=(1,) * len(shp))
    perm_dims = [shp[p] for p in perm]
    for src_idx, rev_pcoord in enumerate(product(*[range(d) for d in reversed(perm_dims)])):
        pcoord = tuple(reversed(rev_pcoord))
        dest_idx = 0
        for p_dim, c_val in zip(perm, pcoord):
            dest_idx += c_val * strides[p_dim]
        out[dest_idx] = flat_src[src_idx]
    final_elems = tuple(x for x in out if x is not None)
    if len(final_elems) != total:
        return None
    return ConstArrayValue(shape=shp, elements=final_elems, lower_bounds=(1,) * len(shp))


def eval_transpose_const(mat: ConstArrayValue) -> ConstArrayValue | None:
    """Fold Fortran TRANSPOSE(MATRIX) on a rank-2 constant array."""
    if len(mat.shape) != 2:
        return None
    rows, cols = mat.shape
    out: list[ScalarConstValue] = []
    for i in range(rows):
        for j in range(cols):
            out.append(mat.elements[i + j * rows])
    return ConstArrayValue(shape=(cols, rows), elements=tuple(out), lower_bounds=(1, 1))


def _identity_for_reduction(
    op_tag: str,
    sample: ScalarConstValue,
) -> ScalarConstValue | None:
    if op_tag == "SUM":
        if isinstance(sample, complex):
            return 0j
        if isinstance(sample, Decimal):
            return Decimal(0)
        if isinstance(sample, float):
            return 0.0
        if isinstance(sample, int) and not isinstance(sample, bool):
            return 0
        return None
    if op_tag == "PRODUCT":
        if isinstance(sample, complex):
            return 1 + 0j
        if isinstance(sample, Decimal):
            return Decimal(1)
        if isinstance(sample, float):
            return 1.0
        if isinstance(sample, int) and not isinstance(sample, bool):
            return 1
        return None
    if op_tag == "ANY":
        return False
    if op_tag == "ALL":
        return True
    if op_tag == "PARITY":
        return False
    if op_tag == "COUNT":
        return 0
    if op_tag == "IALL":
        return -1
    if op_tag in ("IANY", "IPARITY"):
        return 0
    if op_tag == "NORM2":
        return 0.0
    return None


def _empty_minmax_identity(
    op_tag: str,
    elem_type: IntrinsicTypeExpr | None,
    sample: ScalarConstValue | None,
    int_w: int,
    real_w: int,
) -> ScalarConstValue | None:
    if elem_type is not None:
        cat = elem_type.category
        kw = (
            elem_type.kind.expression.value
            if isinstance(elem_type.kind, ExplicitKind) and isinstance(elem_type.kind.expression, IntegerLiteral)
            else (int_w if cat is IntrinsicCategory.INTEGER else real_w)
        )
        if cat is IntrinsicCategory.INTEGER:
            hi = (1 << (kw * 8 - 1)) - 1
            return hi if op_tag == "MINVAL" else (-hi - 1)
        if cat is IntrinsicCategory.REAL:
            hi_r = _MODEL_BY_TYPE.get(default_real_type_name(kw), {}).get("HUGE")
            if not isinstance(hi_r, (int, float, Decimal)):
                hi_r = 3.4028234663852886e38 if kw <= 4 else 1.7976931348623157e308
            return hi_r if op_tag == "MINVAL" else -hi_r
        if cat is IntrinsicCategory.CHARACTER:
            clen = (
                elem_type.character_length.expression.value
                if isinstance(elem_type.character_length, ExplicitCharacterLength)
                and isinstance(elem_type.character_length.expression, IntegerLiteral)
                else 1
            )
            return (chr(255) if op_tag == "MINVAL" else chr(0)) * max(0, clen)
    if isinstance(sample, int) and not isinstance(sample, bool):
        hi = (1 << (int_w * 8 - 1)) - 1
        return hi if op_tag == "MINVAL" else (-hi - 1)
    if isinstance(sample, Decimal):
        hi_d = _MODEL_BY_TYPE[default_real_type_name(16)]["HUGE"]
        return hi_d if op_tag == "MINVAL" else -hi_d
    if isinstance(sample, float):
        hi_f = 3.4028234663852886e38 if real_w <= 4 else 1.7976931348623157e308
        return hi_f if op_tag == "MINVAL" else -hi_f
    if isinstance(sample, str):
        return (chr(255) if op_tag == "MINVAL" else chr(0)) * len(sample)
    return None


def _empty_reduction_value(
    op_tag: str,
    elem_type: IntrinsicTypeExpr | None,
    sample: ScalarConstValue | None,
    int_w: int,
    real_w: int,
) -> ScalarConstValue | None:
    if op_tag in ("MINVAL", "MAXVAL"):
        return _empty_minmax_identity(op_tag, elem_type, sample, int_w, real_w)
    if op_tag in ("ANY", "PARITY"):
        return False
    if op_tag == "ALL":
        return True
    if op_tag in ("COUNT", "IANY", "IPARITY"):
        return 0
    if op_tag == "IALL":
        return -1
    if op_tag == "NORM2":
        return 0.0
    if op_tag in ("SUM", "PRODUCT"):
        if sample is not None:
            return _identity_for_reduction(op_tag, sample)
        if elem_type is not None:
            if elem_type.category is IntrinsicCategory.INTEGER:
                return 0 if op_tag == "SUM" else 1
            if elem_type.category is IntrinsicCategory.REAL:
                return 0.0 if op_tag == "SUM" else 1.0
            if elem_type.category is IntrinsicCategory.COMPLEX:
                return 0j if op_tag == "SUM" else (1 + 0j)
    return None


def _fold_group(
    op_tag: str,
    vals: list[ScalarConstValue],
    sample: ScalarConstValue | None,
    elem_type: IntrinsicTypeExpr | None = None,
    int_w: int = 4,
    real_w: int = 4,
) -> ScalarConstValue | None:
    if not vals:
        return _empty_reduction_value(op_tag, elem_type, sample, int_w, real_w)
    if sample is None:
        sample = vals[0]
    if op_tag == "COUNT":
        return sum(1 for v in vals if v is True)
    if op_tag == "ANY":
        return any(bool(v) for v in vals)
    if op_tag == "ALL":
        return all(bool(v) for v in vals)
    if op_tag == "PARITY":
        res_p = False
        for v in vals:
            res_p = res_p != bool(v)
        return res_p
    if op_tag in ("IALL", "IANY", "IPARITY"):
        acc_i = -1 if op_tag == "IALL" else 0
        for v in vals:
            if isinstance(v, bool) or not isinstance(v, int):
                return None
            if op_tag == "IALL":
                acc_i &= v
            elif op_tag == "IANY":
                acc_i |= v
            else:
                acc_i ^= v
        return acc_i
    if op_tag == "NORM2":
        if any(isinstance(v, Decimal) for v in vals):
            acc_sq = Decimal(0)
            for v in vals:
                if isinstance(v, bool) or not isinstance(v, (int, float, Decimal, complex)):
                    return None
                mag = abs(v)
                dv = to_extended_real(mag) if isinstance(mag, (int, float, Decimal)) else None
                if dv is None:
                    return None
                acc_sq = EXTENDED_REAL_CTX.add(acc_sq, EXTENDED_REAL_CTX.multiply(dv, dv))
            return EXTENDED_REAL_CTX.sqrt(acc_sq)
        mags: list[float] = []
        for v in vals:
            if isinstance(v, bool) or not isinstance(v, (int, float, complex)):
                return None
            mags.append(float(abs(v)))
        return math.hypot(*mags) if mags else 0.0
    if op_tag == "SUM":
        acc = _identity_for_reduction("SUM", sample)
        if acc is None:
            return None
        for v in vals:
            if isinstance(v, bool) or not isinstance(v, (int, float, Decimal, complex)):
                return None
            if isinstance(acc, Decimal) or isinstance(v, Decimal):
                da = to_extended_real(acc) if not isinstance(acc, complex) else None
                dv = to_extended_real(v) if not isinstance(v, complex) else None
                if da is None or dv is None:
                    return None
                acc = EXTENDED_REAL_CTX.add(da, dv)
            else:
                acc = acc + v  # type: ignore[operator]
        return acc
    if op_tag == "PRODUCT":
        acc_p = _identity_for_reduction("PRODUCT", sample)
        if acc_p is None:
            return None
        for v in vals:
            if isinstance(v, bool) or not isinstance(v, (int, float, Decimal, complex)):
                return None
            if isinstance(acc_p, Decimal) or isinstance(v, Decimal):
                da = to_extended_real(acc_p) if not isinstance(acc_p, complex) else None
                dv = to_extended_real(v) if not isinstance(v, complex) else None
                if da is None or dv is None:
                    return None
                acc_p = EXTENDED_REAL_CTX.multiply(da, dv)
            else:
                acc_p = acc_p * v  # type: ignore[operator]
        return acc_p
    if op_tag in ("MINVAL", "MAXVAL"):
        if all(isinstance(v, str) for v in vals):
            svals = [str(v) for v in vals]
            return min(svals) if op_tag == "MINVAL" else max(svals)
        if all(isinstance(v, (int, float, Decimal)) and not isinstance(v, bool) for v in vals):
            nvals = [v for v in vals if isinstance(v, (int, float, Decimal))]
            return min(nvals) if op_tag == "MINVAL" else max(nvals)  # type: ignore[type-var]
        return None
    return None


def eval_reduction_const(
    op_tag: str,
    arr: ConstArrayValue,
    dim: int | None,
    mask: SemanticConstValue | None,
    *,
    elem_type: IntrinsicTypeExpr | None = None,
    int_w: int = 4,
    real_w: int = 4,
) -> SemanticConstValue | None:
    """Fold SUM/PRODUCT/MINVAL/MAXVAL/ANY/ALL/COUNT/IALL/IANY/IPARITY/PARITY/NORM2."""
    rank = len(arr.shape)
    if dim is not None and not (1 <= dim <= rank):
        return None
    if not arr.elements:
        if dim is None or rank <= 1:
            return _empty_reduction_value(op_tag, elem_type, None, int_w, real_w)
        axis = dim - 1
        out_dims = arr.shape[:axis] + arr.shape[axis + 1 :]
        total_out = _prod(out_dims)
        if total_out == 0:
            return ConstArrayValue(shape=out_dims, elements=(), lower_bounds=(1,) * len(out_dims))
        fill_v = _empty_reduction_value(op_tag, elem_type, None, int_w, real_w)
        if fill_v is None:
            return None
        return ConstArrayValue(shape=out_dims, elements=(fill_v,) * total_out, lower_bounds=(1,) * len(out_dims))
    sample = arr.elements[0]
    mask_flags: list[bool]
    if mask is None:
        mask_flags = [True] * len(arr.elements)
    elif isinstance(mask, bool):
        mask_flags = [mask] * len(arr.elements)
    elif isinstance(mask, ConstArrayValue):
        if mask.shape != arr.shape or not all(isinstance(e, bool) for e in mask.elements):
            return None
        mask_flags = [bool(e) for e in mask.elements]
    else:
        return None

    if dim is None:
        selected = [e for e, ok in zip(arr.elements, mask_flags) if ok]
        return _fold_group(op_tag, selected, sample, elem_type=elem_type, int_w=int_w, real_w=real_w)
    if rank == 1:
        selected = [e for e, ok in zip(arr.elements, mask_flags) if ok]
        return _fold_group(op_tag, selected, sample, elem_type=elem_type, int_w=int_w, real_w=real_w)

    strides = _col_major_strides(arr.shape)
    axis = dim - 1
    out_dims = arr.shape[:axis] + arr.shape[axis + 1 :]
    out_elems: list[ScalarConstValue] = []
    for rev_out in product(*[range(d) for d in reversed(out_dims)]):
        ocoord = list(reversed(rev_out))
        selected_slice: list[ScalarConstValue] = []
        for k in range(arr.shape[axis]):
            full = [*ocoord[:axis], k, *ocoord[axis:]]
            flat = sum(c * st for c, st in zip(full, strides))
            if mask_flags[flat]:
                selected_slice.append(arr.elements[flat])
        folded = _fold_group(op_tag, selected_slice, sample, elem_type=elem_type, int_w=int_w, real_w=real_w)
        if folded is None:
            return None
        out_elems.append(folded)
    return ConstArrayValue(shape=out_dims, elements=tuple(out_elems), lower_bounds=(1,) * len(out_dims))


def _dot_or_mul_add(
    acc: int | float | Decimal | complex,
    va: int | float | Decimal | complex,
    vb: int | float | Decimal | complex,
) -> int | float | Decimal | complex | None:
    if isinstance(acc, Decimal) or isinstance(va, Decimal) or isinstance(vb, Decimal):
        if isinstance(acc, complex) or isinstance(va, complex) or isinstance(vb, complex):
            try:
                ca = complex(float(acc), 0.0) if isinstance(acc, Decimal) else complex(acc)
                cva = complex(float(va), 0.0) if isinstance(va, Decimal) else complex(va)
                cvb = complex(float(vb), 0.0) if isinstance(vb, Decimal) else complex(vb)
            except OverflowError:
                return None
            return ca + (cva * cvb)
        da = to_extended_real(acc)
        dva = to_extended_real(va)
        dvb = to_extended_real(vb)
        if da is None or dva is None or dvb is None:
            return None
        return EXTENDED_REAL_CTX.add(da, EXTENDED_REAL_CTX.multiply(dva, dvb))
    return acc + (va * vb)


def eval_dot_product_const(
    a: ConstArrayValue,
    b: ConstArrayValue,
) -> ScalarConstValue | None:
    """Fold DOT_PRODUCT(VECTOR_A, VECTOR_B)."""
    if len(a.shape) != 1 or len(b.shape) != 1 or a.shape != b.shape:
        return None
    if not a.elements:
        return 0
    if isinstance(a.elements[0], bool) and isinstance(b.elements[0], bool):
        return any(bool(x) and bool(y) for x, y in zip(a.elements, b.elements))
    total: int | float | Decimal | complex = 0
    has_cplx = any(isinstance(x, complex) for x in (*a.elements, *b.elements))
    has_dec = any(isinstance(x, Decimal) for x in (*a.elements, *b.elements))
    has_flt = any(isinstance(x, float) for x in (*a.elements, *b.elements))
    for x, y in zip(a.elements, b.elements):
        if isinstance(x, bool) or isinstance(y, bool) or not isinstance(x, (int, float, Decimal, complex)) or not isinstance(y, (int, float, Decimal, complex)):
            return None
        lx = x.conjugate() if isinstance(x, complex) else x
        nxt = _dot_or_mul_add(total, lx, y)
        if nxt is None:
            return None
        total = nxt
    if has_cplx:
        return complex(float(total), 0.0) if isinstance(total, Decimal) else complex(total)
    if has_dec:
        if isinstance(total, Decimal):
            return total
        if isinstance(total, (int, float)):
            return to_extended_real(total)
        return None
    if has_flt:
        return float(total.real if isinstance(total, complex) else total)
    return total


def eval_matmul_const(
    a: ConstArrayValue,
    b: ConstArrayValue,
) -> ConstArrayValue | None:
    """Fold MATMUL(MATRIX_A, MATRIX_B) on rank-1/2 arrays."""
    ra, rb = len(a.shape), len(b.shape)
    if ra not in (1, 2) or rb not in (1, 2) or (ra == 1 and rb == 1):
        return None
    is_log = bool(a.elements and isinstance(a.elements[0], bool))
    if ra == 2 and rb == 2:
        m, k = a.shape
        k2, n = b.shape
        if k != k2:
            return None
        out: list[ScalarConstValue] = []
        for j in range(n):
            for i in range(m):
                if is_log:
                    acc_b = any(bool(a.elements[i + p * m]) and bool(b.elements[p + j * k]) for p in range(k))
                    out.append(acc_b)
                else:
                    acc_num: int | float | Decimal | complex = 0
                    for p in range(k):
                        va, vb = a.elements[i + p * m], b.elements[p + j * k]
                        if isinstance(va, bool) or isinstance(vb, bool) or not isinstance(va, (int, float, Decimal, complex)) or not isinstance(vb, (int, float, Decimal, complex)):
                            return None
                        nxt_mm = _dot_or_mul_add(acc_num, va, vb)
                        if nxt_mm is None:
                            return None
                        acc_num = nxt_mm
                    out.append(acc_num)
        return ConstArrayValue(shape=(m, n), elements=tuple(out), lower_bounds=(1, 1))
    if ra == 2 and rb == 1:
        m, k = a.shape
        if k != b.shape[0]:
            return None
        out_mv: list[ScalarConstValue] = []
        for i in range(m):
            if is_log:
                out_mv.append(any(bool(a.elements[i + p * m]) and bool(b.elements[p]) for p in range(k)))
            else:
                acc_mv: int | float | Decimal | complex = 0
                for p in range(k):
                    va, vb = a.elements[i + p * m], b.elements[p]
                    if isinstance(va, bool) or isinstance(vb, bool) or not isinstance(va, (int, float, Decimal, complex)) or not isinstance(vb, (int, float, Decimal, complex)):
                        return None
                    nxt_mv = _dot_or_mul_add(acc_mv, va, vb)
                    if nxt_mv is None:
                        return None
                    acc_mv = nxt_mv
                out_mv.append(acc_mv)
        return ConstArrayValue(shape=(m,), elements=tuple(out_mv), lower_bounds=(1,))
    # ra == 1 and rb == 2
    k = a.shape[0]
    k2, n = b.shape
    if k != k2:
        return None
    out_vm: list[ScalarConstValue] = []
    for j in range(n):
        if is_log:
            out_vm.append(any(bool(a.elements[p]) and bool(b.elements[p + j * k]) for p in range(k)))
        else:
            acc_vm: int | float | Decimal | complex = 0
            for p in range(k):
                va, vb = a.elements[p], b.elements[p + j * k]
                if isinstance(va, bool) or isinstance(vb, bool) or not isinstance(va, (int, float, Decimal, complex)) or not isinstance(vb, (int, float, Decimal, complex)):
                    return None
                nxt_vm = _dot_or_mul_add(acc_vm, va, vb)
                if nxt_vm is None:
                    return None
                acc_vm = nxt_vm
            out_vm.append(acc_vm)
    return ConstArrayValue(shape=(n,), elements=tuple(out_vm), lower_bounds=(1,))


def eval_merge_const(
    tsrc: SemanticConstValue,
    fsrc: SemanticConstValue,
    mask: SemanticConstValue,
) -> SemanticConstValue | None:
    """Fold MERGE(TSOURCE, FSOURCE, MASK) for scalar and conformable array arguments."""
    arrays = [v for v in (tsrc, fsrc, mask) if isinstance(v, ConstArrayValue)]
    if not arrays:
        return (tsrc if mask else fsrc) if isinstance(mask, bool) else None
    ref_shape = arrays[0].shape
    if any(a.shape != ref_shape for a in arrays):
        return None
    total = len(arrays[0].elements)
    t_elems = tsrc.elements if isinstance(tsrc, ConstArrayValue) else (tsrc,) * total
    f_elems = fsrc.elements if isinstance(fsrc, ConstArrayValue) else (fsrc,) * total
    m_elems = mask.elements if isinstance(mask, ConstArrayValue) else (mask,) * total
    out: list[ScalarConstValue] = []
    for te, fe, me in zip(t_elems, f_elems, m_elems):
        if not isinstance(me, bool):
            return None
        out.append(te if me else fe)
    return ConstArrayValue(shape=ref_shape, elements=tuple(out), lower_bounds=(1,) * len(ref_shape))


def eval_pack_const(
    arr: ConstArrayValue,
    mask: SemanticConstValue,
    vec: ConstArrayValue | None,
) -> ConstArrayValue | None:
    """Fold PACK(ARRAY, MASK[, VECTOR])."""
    if isinstance(mask, bool):
        flags = [mask] * len(arr.elements)
    elif isinstance(mask, ConstArrayValue) and mask.shape == arr.shape and all(isinstance(x, bool) for x in mask.elements):
        flags = [bool(x) for x in mask.elements]
    else:
        return None
    picked = [e for e, ok in zip(arr.elements, flags) if ok]
    if vec is not None:
        if len(vec.shape) != 1 or len(vec.elements) < len(picked):
            return None
        picked.extend(vec.elements[len(picked) :])
    return ConstArrayValue(shape=(len(picked),), elements=tuple(picked), lower_bounds=(1,))


def eval_unpack_const(
    vec: ConstArrayValue,
    mask: ConstArrayValue,
    field_val: SemanticConstValue,
) -> ConstArrayValue | None:
    """Fold UNPACK(VECTOR, MASK, FIELD)."""
    if len(vec.shape) != 1 or not all(isinstance(x, bool) for x in mask.elements):
        return None
    total = len(mask.elements)
    if isinstance(field_val, ConstArrayValue):
        if field_val.shape != mask.shape:
            return None
        f_elems = list(field_val.elements)
    else:
        f_elems = [field_val] * total
    vi = 0
    out: list[ScalarConstValue] = []
    for m_flag, f_item in zip(mask.elements, f_elems):
        if m_flag:
            if vi >= len(vec.elements):
                return None
            out.append(vec.elements[vi])
            vi += 1
        else:
            out.append(f_item)
    return ConstArrayValue(shape=mask.shape, elements=tuple(out), lower_bounds=(1,) * len(mask.shape))


def eval_cshift_const(
    arr: ConstArrayValue,
    shift: int | ConstArrayValue,
    dim: int,
) -> ConstArrayValue | None:
    """Fold CSHIFT(ARRAY, SHIFT[, DIM])."""
    rank = len(arr.shape)
    if not (1 <= dim <= rank):
        return None
    if not arr.elements:
        return arr
    axis = dim - 1
    extent = arr.shape[axis]
    if extent <= 0:
        return arr
    strides = _col_major_strides(arr.shape)
    out: list[ScalarConstValue | None] = [None] * len(arr.elements)
    slice_dims = arr.shape[:axis] + arr.shape[axis + 1 :]
    if isinstance(shift, int) and not isinstance(shift, bool):
        for rev_sc in product(*[range(d) for d in reversed(slice_dims)]):
            sc = list(reversed(rev_sc))
            for k in range(extent):
                src_k = (k + shift) % extent
                dst_flat = sum(c * st for c, st in zip([*sc[:axis], k, *sc[axis:]], strides))
                src_flat = sum(c * st for c, st in zip([*sc[:axis], src_k, *sc[axis:]], strides))
                out[dst_flat] = arr.elements[src_flat]
    elif isinstance(shift, ConstArrayValue) and shift.shape == slice_dims:
        s_strides = _col_major_strides(slice_dims)
        for rev_sc in product(*[range(d) for d in reversed(slice_dims)]):
            sc = list(reversed(rev_sc))
            s_flat = sum(c * st for c, st in zip(sc, s_strides))
            sv = shift.elements[s_flat]
            if not isinstance(sv, int) or isinstance(sv, bool):
                return None
            for k in range(extent):
                src_k = (k + sv) % extent
                dst_flat = sum(c * st for c, st in zip([*sc[:axis], k, *sc[axis:]], strides))
                src_flat = sum(c * st for c, st in zip([*sc[:axis], src_k, *sc[axis:]], strides))
                out[dst_flat] = arr.elements[src_flat]
    else:
        return None
    final_elems = tuple(x for x in out if x is not None)
    if len(final_elems) != len(arr.elements):
        return None
    return ConstArrayValue(shape=arr.shape, elements=final_elems, lower_bounds=(1,) * rank)


def eval_eoshift_const(
    arr: ConstArrayValue,
    shift: int | ConstArrayValue,
    boundary: SemanticConstValue | None,
    dim: int,
    default_elem: ScalarConstValue,
) -> ConstArrayValue | None:
    """Fold EOSHIFT(ARRAY, SHIFT[, BOUNDARY, DIM])."""
    rank = len(arr.shape)
    if not (1 <= dim <= rank):
        return None
    if not arr.elements:
        return arr
    axis = dim - 1
    extent = arr.shape[axis]
    strides = _col_major_strides(arr.shape)
    slice_dims = arr.shape[:axis] + arr.shape[axis + 1 :]
    s_strides = _col_major_strides(slice_dims)
    out: list[ScalarConstValue | None] = [None] * len(arr.elements)
    for rev_sc in product(*[range(d) for d in reversed(slice_dims)]):
        sc = list(reversed(rev_sc))
        s_flat = sum(c * st for c, st in zip(sc, s_strides))
        if isinstance(shift, int) and not isinstance(shift, bool):
            sv = shift
        elif isinstance(shift, ConstArrayValue) and shift.shape == slice_dims:
            raw_sv = shift.elements[s_flat]
            if not isinstance(raw_sv, int) or isinstance(raw_sv, bool):
                return None
            sv = raw_sv
        else:
            return None
        if boundary is None:
            bval = default_elem
        elif not isinstance(boundary, ConstArrayValue):
            bval = boundary
        elif boundary.shape == slice_dims:
            bval = boundary.elements[s_flat]
        else:
            return None
        for k in range(extent):
            src_k = k + sv
            dst_flat = sum(c * st for c, st in zip([*sc[:axis], k, *sc[axis:]], strides))
            if 0 <= src_k < extent:
                src_flat = sum(c * st for c, st in zip([*sc[:axis], src_k, *sc[axis:]], strides))
                out[dst_flat] = arr.elements[src_flat]
            else:
                out[dst_flat] = bval
    final_elems = tuple(x for x in out if x is not None)
    if len(final_elems) != len(arr.elements):
        return None
    return ConstArrayValue(shape=arr.shape, elements=final_elems, lower_bounds=(1,) * rank)


def eval_spread_const(
    src: SemanticConstValue,
    dim: int,
    ncopies: int,
) -> ConstArrayValue | None:
    """Fold SPREAD(SOURCE, DIM, NCOPIES)."""
    n_c = max(0, ncopies)
    if not isinstance(src, ConstArrayValue):
        if dim != 1:
            return None
        return ConstArrayValue(shape=(n_c,), elements=(src,) * n_c, lower_bounds=(1,))
    src_rank = len(src.shape)
    if not (1 <= dim <= src_rank + 1):
        return None
    axis = dim - 1
    out_shape = src.shape[:axis] + (n_c,) + src.shape[axis:]
    if _prod(out_shape) > MAX_CONST_ARRAY_ELEMENTS:
        return None
    src_strides = _col_major_strides(src.shape)
    out: list[ScalarConstValue] = []
    for rev_oc in product(*[range(d) for d in reversed(out_shape)]):
        oc = list(reversed(rev_oc))
        sc = oc[:axis] + oc[axis + 1 :]
        flat = sum(c * st for c, st in zip(sc, src_strides))
        out.append(src.elements[flat])
    return ConstArrayValue(shape=out_shape, elements=tuple(out), lower_bounds=(1,) * len(out_shape))


def _resolve_loc_mask(arr: ConstArrayValue, mask: SemanticConstValue | None) -> list[bool] | None:
    if mask is None:
        return [True] * len(arr.elements)
    if isinstance(mask, bool):
        return [mask] * len(arr.elements)
    if isinstance(mask, ConstArrayValue) and mask.shape == arr.shape and all(isinstance(e, bool) for e in mask.elements):
        return [bool(e) for e in mask.elements]
    return None


def _loc_is_better(op_tag: str, cand: ScalarConstValue, best: ScalarConstValue, back: bool) -> bool | None:
    if isinstance(cand, str) and isinstance(best, str):
        w = max(len(cand), len(best))
        c_p, b_p = cand.ljust(w), best.ljust(w)
        return (c_p <= b_p if back else c_p < b_p) if op_tag == "MINLOC" else (c_p >= b_p if back else c_p > b_p)
    if (
        not isinstance(cand, bool)
        and not isinstance(best, bool)
        and isinstance(cand, (int, float, Decimal))
        and isinstance(best, (int, float, Decimal))
    ):
        if (isinstance(cand, float) and math.isnan(cand)) or (isinstance(cand, Decimal) and cand.is_nan()):
            return False
        if (isinstance(best, float) and math.isnan(best)) or (isinstance(best, Decimal) and best.is_nan()):
            return True
        return (cand <= best if back else cand < best) if op_tag == "MINLOC" else (cand >= best if back else cand > best)
    return None


def eval_minmaxloc_const(
    op_tag: str,
    arr: ConstArrayValue,
    dim: int | None,
    mask: SemanticConstValue | None,
    back: bool = False,
) -> SemanticConstValue | None:
    """Fold MINLOC / MAXLOC with optional DIM, MASK, and BACK."""
    rank = len(arr.shape)
    if rank == 0 or (dim is not None and not (1 <= dim <= rank)):
        return None
    mask_flags = _resolve_loc_mask(arr, mask)
    if mask_flags is None:
        return None
    if not arr.elements:
        if dim is None:
            return ConstArrayValue(shape=(rank,), elements=(0,) * rank, lower_bounds=(1,))
        if rank == 1:
            return 0
        axis = dim - 1
        out_dims = arr.shape[:axis] + arr.shape[axis + 1 :]
        return ConstArrayValue(shape=out_dims, elements=(0,) * _prod(out_dims), lower_bounds=(1,) * len(out_dims))

    strides = _col_major_strides(arr.shape)
    if dim is None:
        best_val: ScalarConstValue | None = None
        best_coord: tuple[int, ...] = (0,) * rank
        for rev_coord in product(*[range(d) for d in reversed(arr.shape)]):
            coord = tuple(reversed(rev_coord))
            flat = sum(c * st for c, st in zip(coord, strides))
            if not mask_flags[flat]:
                continue
            cand = arr.elements[flat]
            if best_val is None:
                best_val = cand
                best_coord = tuple(c + 1 for c in coord)
            else:
                better = _loc_is_better(op_tag, cand, best_val, back)
                if better is None:
                    return None
                if better:
                    best_val = cand
                    best_coord = tuple(c + 1 for c in coord)
        return ConstArrayValue(shape=(rank,), elements=best_coord, lower_bounds=(1,))

    axis = dim - 1
    if rank == 1:
        best_v1: ScalarConstValue | None = None
        best_i1 = 0
        for k in range(arr.shape[0]):
            if not mask_flags[k]:
                continue
            cand = arr.elements[k]
            if best_v1 is None:
                best_v1 = cand
                best_i1 = k + 1
            else:
                better = _loc_is_better(op_tag, cand, best_v1, back)
                if better is None:
                    return None
                if better:
                    best_v1 = cand
                    best_i1 = k + 1
        return best_i1

    out_dims = arr.shape[:axis] + arr.shape[axis + 1 :]
    out_elems: list[ScalarConstValue] = []
    for rev_out in product(*[range(d) for d in reversed(out_dims)]):
        ocoord = list(reversed(rev_out))
        best_vs: ScalarConstValue | None = None
        best_ks = 0
        for k in range(arr.shape[axis]):
            full = [*ocoord[:axis], k, *ocoord[axis:]]
            flat = sum(c * st for c, st in zip(full, strides))
            if not mask_flags[flat]:
                continue
            cand = arr.elements[flat]
            if best_vs is None:
                best_vs = cand
                best_ks = k + 1
            else:
                better = _loc_is_better(op_tag, cand, best_vs, back)
                if better is None:
                    return None
                if better:
                    best_vs = cand
                    best_ks = k + 1
        out_elems.append(best_ks)
    return ConstArrayValue(shape=out_dims, elements=tuple(out_elems), lower_bounds=(1,) * len(out_dims))


def _findloc_eq(a: ScalarConstValue, b: ScalarConstValue) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and (a is b)
    if isinstance(a, str) and isinstance(b, str):
        w = max(len(a), len(b))
        return a.ljust(w) == b.ljust(w)
    if isinstance(a, (int, float, Decimal, complex)) and isinstance(b, (int, float, Decimal, complex)):
        return a == b
    return False


def eval_findloc_const(
    arr: ConstArrayValue,
    target: ScalarConstValue,
    dim: int | None,
    mask: SemanticConstValue | None,
    back: bool = False,
) -> SemanticConstValue | None:
    """Fold FINDLOC(ARRAY, VALUE[, DIM, MASK, BACK])."""
    rank = len(arr.shape)
    if rank == 0 or (dim is not None and not (1 <= dim <= rank)):
        return None
    mask_flags = _resolve_loc_mask(arr, mask)
    if mask_flags is None:
        return None
    if not arr.elements:
        if dim is None:
            return ConstArrayValue(shape=(rank,), elements=(0,) * rank, lower_bounds=(1,))
        if rank == 1:
            return 0
        axis = dim - 1
        out_dims = arr.shape[:axis] + arr.shape[axis + 1 :]
        return ConstArrayValue(shape=out_dims, elements=(0,) * _prod(out_dims), lower_bounds=(1,) * len(out_dims))

    strides = _col_major_strides(arr.shape)
    if dim is None:
        hit_coord: tuple[int, ...] = (0,) * rank
        found = False
        coords = list(product(*[range(d) for d in reversed(arr.shape)]))
        for rev_coord in (reversed(coords) if back else coords):
            coord = tuple(reversed(rev_coord))
            flat = sum(c * st for c, st in zip(coord, strides))
            if mask_flags[flat] and _findloc_eq(arr.elements[flat], target):
                hit_coord = tuple(c + 1 for c in coord)
                found = True
                break
        return ConstArrayValue(
            shape=(rank,),
            elements=hit_coord if found else (0,) * rank,
            lower_bounds=(1,),
        )

    axis = dim - 1
    k_range = range(arr.shape[axis] - 1, -1, -1) if back else range(arr.shape[axis])
    if rank == 1:
        for k in k_range:
            if mask_flags[k] and _findloc_eq(arr.elements[k], target):
                return k + 1
        return 0

    out_dims = arr.shape[:axis] + arr.shape[axis + 1 :]
    out_elems: list[ScalarConstValue] = []
    for rev_out in product(*[range(d) for d in reversed(out_dims)]):
        ocoord = list(reversed(rev_out))
        hit_k = 0
        for k in k_range:
            full = [*ocoord[:axis], k, *ocoord[axis:]]
            flat = sum(c * st for c, st in zip(full, strides))
            if mask_flags[flat] and _findloc_eq(arr.elements[flat], target):
                hit_k = k + 1
                break
        out_elems.append(hit_k)
    return ConstArrayValue(shape=out_dims, elements=tuple(out_elems), lower_bounds=(1,) * len(out_dims))


def _pack_scalar_bytes(
    val: ScalarConstValue,
    texpr: IntrinsicTypeExpr | None,
    int_w: int,
    real_w: int,
) -> bytes | None:
    if isinstance(val, bool):
        kw = (
            texpr.kind.expression.value
            if texpr is not None and isinstance(texpr.kind, ExplicitKind) and isinstance(texpr.kind.expression, IntegerLiteral)
            else int_w
        )
        iv = 1 if val else 0
        return iv.to_bytes(kw, "little", signed=False)
    if isinstance(val, int):
        kw = (
            texpr.kind.expression.value
            if texpr is not None and isinstance(texpr.kind, ExplicitKind) and isinstance(texpr.kind.expression, IntegerLiteral)
            else int_w
        )
        if texpr is not None and texpr.category is IntrinsicCategory.REAL:
            return struct.pack("<f" if kw <= 4 else "<d", float(val))
        mask_bits = (1 << (kw * 8)) - 1
        return (val & mask_bits).to_bytes(kw, "little", signed=False)
    if isinstance(val, (float, Decimal)):
        kw = (
            texpr.kind.expression.value
            if texpr is not None and isinstance(texpr.kind, ExplicitKind) and isinstance(texpr.kind.expression, IntegerLiteral)
            else real_w
        )
        try:
            fval_b = float(val)
        except OverflowError:
            return None
        return struct.pack("<f" if kw <= 4 else "<d", fval_b)
    if isinstance(val, complex):
        kw = (
            texpr.kind.expression.value
            if texpr is not None and isinstance(texpr.kind, ExplicitKind) and isinstance(texpr.kind.expression, IntegerLiteral)
            else real_w
        )
        return struct.pack("<ff" if kw <= 4 else "<dd", val.real, val.imag)
    if isinstance(val, str):
        raw_b = val.encode("latin-1", errors="replace")
        if (
            texpr is not None
            and texpr.category is IntrinsicCategory.CHARACTER
            and isinstance(texpr.character_length, ExplicitCharacterLength)
            and isinstance(texpr.character_length.expression, IntegerLiteral)
        ):
            clen = max(0, texpr.character_length.expression.value)
            return raw_b.ljust(clen, b" ")[:clen]
        return raw_b
    return None


def _elem_byte_size(texpr: IntrinsicTypeExpr, int_w: int, real_w: int) -> int | None:
    cat = texpr.category
    kw = (
        texpr.kind.expression.value
        if isinstance(texpr.kind, ExplicitKind) and isinstance(texpr.kind.expression, IntegerLiteral)
        else (int_w if cat in (IntrinsicCategory.INTEGER, IntrinsicCategory.LOGICAL) else (1 if cat is IntrinsicCategory.CHARACTER else real_w))
    )
    if cat in (IntrinsicCategory.INTEGER, IntrinsicCategory.LOGICAL, IntrinsicCategory.REAL):
        return kw
    if cat is IntrinsicCategory.COMPLEX:
        return kw * 2
    if cat is IntrinsicCategory.CHARACTER:
        if isinstance(texpr.character_length, ExplicitCharacterLength) and isinstance(texpr.character_length.expression, IntegerLiteral):
            return max(0, texpr.character_length.expression.value) * kw
        return None
    return None


def _unpack_scalar_bytes(
    buf: bytes,
    texpr: IntrinsicTypeExpr,
    int_w: int,
    real_w: int,
) -> ScalarConstValue | None:
    cat = texpr.category
    kw = (
        texpr.kind.expression.value
        if isinstance(texpr.kind, ExplicitKind) and isinstance(texpr.kind.expression, IntegerLiteral)
        else (int_w if cat in (IntrinsicCategory.INTEGER, IntrinsicCategory.LOGICAL) else (1 if cat is IntrinsicCategory.CHARACTER else real_w))
    )
    if cat is IntrinsicCategory.INTEGER:
        if len(buf) < kw:
            buf = buf.ljust(kw, b"\x00")
        return int.from_bytes(buf[:kw], "little", signed=True)
    if cat is IntrinsicCategory.LOGICAL:
        if len(buf) < kw:
            buf = buf.ljust(kw, b"\x00")
        return int.from_bytes(buf[:kw], "little", signed=False) != 0
    if cat is IntrinsicCategory.REAL:
        sz = 4 if kw <= 4 else 8
        if len(buf) < sz:
            buf = buf.ljust(sz, b"\x00")
        return struct.unpack("<f" if sz == 4 else "<d", buf[:sz])[0]
    if cat is IntrinsicCategory.COMPLEX:
        sz = 8 if kw <= 4 else 16
        if len(buf) < sz:
            buf = buf.ljust(sz, b"\x00")
        re_v, im_v = struct.unpack("<ff" if sz == 8 else "<dd", buf[:sz])
        return complex(re_v, im_v)
    if cat is IntrinsicCategory.CHARACTER:
        clen = (
            texpr.character_length.expression.value
            if isinstance(texpr.character_length, ExplicitCharacterLength) and isinstance(texpr.character_length.expression, IntegerLiteral)
            else len(buf)
        )
        b_slice = buf[:clen].ljust(clen, b"\x00")
        return b_slice.decode("latin-1")
    return None


def eval_transfer_bytes_for_const(
    src: SemanticConstValue,
    src_type: IntrinsicTypeExpr | None,
    int_w: int = 4,
    real_w: int = 4,
) -> bytes | None:
    """Pack *src* into little-endian Fortran storage bytes."""
    if isinstance(src, ConstArrayValue):
        parts: list[bytes] = []
        for el in src.elements:
            b = _pack_scalar_bytes(el, src_type, int_w, real_w)
            if b is None:
                return None
            parts.append(b)
        return b"".join(parts)
    return _pack_scalar_bytes(src, src_type, int_w, real_w)


def eval_transfer_const(
    src: SemanticConstValue | None,
    mold_type: IntrinsicTypeExpr,
    mold_rank: int,
    size_val: int | None,
    *,
    src_type: IntrinsicTypeExpr | None = None,
    int_w: int = 4,
    real_w: int = 4,
    raw_source_bytes: bytes | None = None,
) -> SemanticConstValue | None:
    """Fold TRANSFER(SOURCE, MOLD[, SIZE]) at byte level."""
    if raw_source_bytes is not None:
        raw_bits = raw_source_bytes
    elif src is not None:
        packed = eval_transfer_bytes_for_const(src, src_type, int_w, real_w)
        if packed is None:
            return None
        raw_bits = packed
    else:
        return None

    eb_sz = _elem_byte_size(mold_type, int_w, real_w)
    if eb_sz is None:
        return None
    if size_val is None and mold_rank == 0:
        return _unpack_scalar_bytes(raw_bits, mold_type, int_w, real_w)
    if eb_sz == 0:
        count = max(0, size_val) if size_val is not None else 0
        if count > MAX_CONST_ARRAY_ELEMENTS:
            return None
        empty_s = _unpack_scalar_bytes(b"", mold_type, int_w, real_w)
        if empty_s is None:
            return None
        return ConstArrayValue(shape=(count,), elements=(empty_s,) * count, lower_bounds=(1,))
    count = (
        max(0, size_val)
        if size_val is not None
        else ((len(raw_bits) + eb_sz - 1) // eb_sz if raw_bits else 0)
    )
    if count > MAX_CONST_ARRAY_ELEMENTS:
        return None
    out_els: list[ScalarConstValue] = []
    for idx in range(count):
        chunk = raw_bits[idx * eb_sz : (idx + 1) * eb_sz]
        unpacked = _unpack_scalar_bytes(chunk, mold_type, int_w, real_w)
        if unpacked is None:
            return None
        out_els.append(unpacked)
    return ConstArrayValue(shape=(count,), elements=tuple(out_els), lower_bounds=(1,))
