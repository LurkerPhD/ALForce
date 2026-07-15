"""
intrinsic_handler.py — Pluggable intrinsic function code generation.

Each Fortran intrinsic with non-trivial C++ codegen logic is encapsulated
in a handler class. The registry dispatches by intrinsic name, eliminating
hardcoded `if name == "X":` branches in the generator.

To add a new intrinsic handler:
1. Subclass IntrinsicHandler
2. Implement can_handle() and emit()
3. Register it via register_handler() or add to DEFAULT_HANDLERS
"""

from typing import Optional, List, TYPE_CHECKING

if TYPE_CHECKING:
    from src.codegen.generator import CppGenerator

from src.codegen.runtime_symbols import RTS

# AST node type discriminators (fundamental protocol constants)
_AST_IDENTIFIER = "Identifier"
_AST_BINARY_OP = "BinaryOp"
_AST_ARRAY_CONSTRUCTOR = "ArrayConstructor"


class IntrinsicHandler:
    """Base class for intrinsic function code generators.

    Subclasses override can_handle() and emit() to provide
    special-case code generation for specific Fortran intrinsics.
    """

    # Fortran intrinsic name (uppercase) this handler targets
    name: str = ""

    def can_handle(self, gen: "CppGenerator", node: dict) -> bool:
        """Return True if this handler should process the given call/expr node."""
        return False

    def emit_call(self, gen: "CppGenerator", node: dict) -> Optional[str]:
        """Emit code for a subroutine-style call (Call node).

        Return a C++ expression string if handled, or None to fall through
        to default codegen.
        """
        return None

    def emit_expr(self, gen: "CppGenerator", node: dict) -> Optional[str]:
        """Emit code for a function-style call in expression context (FunctionCall node).

        Return a C++ expression string if handled, or None to fall through.
        """
        return None


# ── Concrete Handlers ──────────────────────────────────────────────

class ConjgHandler(IntrinsicHandler):
    """CONJG: dcomplex arguments use dconjg instead of conjg."""

    name = "CONJG"

    def can_handle(self, gen, node):
        args = node.get("args", [])
        if not args:
            return False
        arg0 = args[0]
        if isinstance(arg0, dict):
            aname = arg0.get("name", "").lower()
            return gen._local_var_types.get(aname) in (
                RTS.f2c_dcomplex_bare, RTS.f2c_dcomplex
            )
        return False

    def _build_call_str(self, gen, node, c_func_override=None):
        """Build a complete C++ call expression: func(args)."""
        c_func = c_func_override or RTS.conjg
        args = node.get("args", [])
        arg_strs = [gen._expr_str(a) for a in args]
        return f"{c_func}({', '.join(arg_strs)})"

    def emit_call(self, gen, node):
        """Return the complete C++ call statement."""
        return f"{self._build_call_str(gen, node, RTS.dconjg)};"

    def emit_expr(self, gen, node):
        """Return the complete C++ expression."""
        return self._build_call_str(gen, node, RTS.dconjg)


class CmplxHandler(IntrinsicHandler):
    """CMPLX: --real8 builds use cmplx_double instead of cmplx_float."""

    name = "CMPLX"

    def can_handle(self, gen, node):
        return gen.real_width == RTS.REAL8_WIDTH

    def emit_expr(self, gen, node):
        args = node.get("args", [])
        arg_strs = [gen._expr_str(a) for a in args]
        return f"{RTS.cmplx_double}({', '.join(arg_strs)})"


class ReshapeHandler(IntrinsicHandler):
    """RESHAPE: unpack shape array, handle PAD/ORDER keyword arguments."""

    name = "RESHAPE"

    def can_handle(self, gen, node):
        return True  # Always handle RESHAPE — it has custom shape unpacking

    def emit_expr(self, gen, node):
        args = node.get("args", [])
        src_str = gen._expr_str(args[0])
        # Extract shape dimensions (Fortran: (/d1, d2/) → d1, d2)
        shape_args = []
        pad_value = None
        order_args = []
        for a in args[1:]:
            if isinstance(a, dict) and a.get("__type__") == _AST_BINARY_OP and a.get("op") == "=":
                kw = a.get("left", {}).get("name", "").lower()
                val = a.get("right")
                if kw == "pad":
                    if isinstance(val, dict) and val.get("__type__") == _AST_ARRAY_CONSTRUCTOR:
                        vals = val.get("values", [])
                        if vals:
                            pad_value = gen._expr_str(vals[0])
                elif kw == "order":
                    if isinstance(val, dict) and val.get("__type__") == _AST_ARRAY_CONSTRUCTOR:
                        for v in val.get("values", []):
                            order_args.append(gen._expr_str(v))
            else:
                shape_args.append(gen._expr_str(a))
        # Determine flat shape list
        _needs_unpack = (len(shape_args) == 1 and
            isinstance(args[1], dict) and args[1].get("__type__") == _AST_ARRAY_CONSTRUCTOR)
        if _needs_unpack:
            _flat_shape = [gen._expr_str(v) for v in args[1].get("values", [])]
        elif len(shape_args) == 0:
            _flat_shape = []
            for a in args[1:]:
                if isinstance(a, dict) and a.get("__type__") == _AST_ARRAY_CONSTRUCTOR:
                    _flat_shape = [gen._expr_str(v) for v in a.get("values", [])]
                    break
        else:
            _flat_shape = list(shape_args)
        shape_init = "{" + ", ".join(_flat_shape) + "}" if _flat_shape else "{}"
        result = f"{RTS.reshape}({src_str}, {shape_init}"
        if pad_value is not None:
            result += f", {pad_value}"
        if order_args:
            order_init = "{" + ", ".join(order_args) + "}"
            result += f", {order_init}"
        result += ")"
        return result


class PresentHandler(IntrinsicHandler):
    """PRESENT: check void* pointer directly, not the typed pointer."""

    name = "PRESENT"

    def can_handle(self, gen, node):
        return bool(node.get("args"))

    def emit_expr(self, gen, node):
        arg0 = node["args"][0]
        if isinstance(arg0, dict) and arg0.get("__type__") == _AST_IDENTIFIER:
            aname = arg0.get("name", "").lower()
            return f"{RTS.present_builtin}(_p_{aname})"
        return f"{RTS.present_builtin}(&({gen._expr_str(arg0)}))"


class AssociatedHandler(IntrinsicHandler):
    """ASSOCIATED: POINTER args must not be dereferenced."""

    name = "ASSOCIATED"

    def can_handle(self, gen, node):
        return True  # Always handle ASSOCIATED for pointer arg handling

    def _build_arg_strs(self, gen, node):
        """Build argument strings with special pointer handling."""
        from src.codegen.generator import _safe_ident
        arg_strs = []
        for a in node.get("args", []):
            if isinstance(a, dict) and a.get("__type__") == _AST_IDENTIFIER:
                aname = a.get("name", "").lower()
                if aname in gen._pointer_vars and not gen._get_var_dim(aname):
                    # Pass pointer value directly, not dereferenced
                    arg_strs.append(_safe_ident(aname))
                else:
                    arg_strs.append(gen._expr_str(a))
            else:
                arg_strs.append(gen._expr_str(a))
        return ", ".join(arg_strs)

    def emit_call(self, gen, node):
        return f"{RTS.associated}({self._build_arg_strs(gen, node)});"

    def emit_expr(self, gen, node):
        return f"{RTS.associated}({self._build_arg_strs(gen, node)})"


class LocHandler(IntrinsicHandler):
    """LOC: Cray pointee returns data address; arr/arr_view uses .data()."""

    name = "LOC"

    def can_handle(self, gen, node):
        return True  # Always handle LOC for special pointer logic

    def emit_expr(self, gen, node):
        from src.codegen.generator import _safe_ident
        args = node.get("args", [])
        # ── Pointee special case ──
        if len(args) == 1:
            _a0 = args[0]
            if isinstance(_a0, dict) and _a0.get("__type__") == _AST_IDENTIFIER:
                _aname0 = _a0.get("name", "").lower()
                if _aname0 in gen._pointee_map and _aname0 not in gen._current_param_names:
                    _ptype = gen._local_var_types.get(_aname0, "")
                    if RTS.arr_prefix in _ptype:
                        return f"reinterpret_cast<{RTS.f2c_ptr_int}>({_safe_ident(_aname0)}.data())"
                    return f"reinterpret_cast<{RTS.f2c_ptr_int}>({_safe_ident(_aname0)})"
        # ── General LOC: arr/arr_view → .data(), fstring arrays → decay ──
        arg_strs = []
        for a in args:
            if isinstance(a, dict) and a.get("__type__") == _AST_IDENTIFIER:
                aname = a.get("name", "").lower()
                vtype = gen._local_var_types.get(aname, "")
                mtype = gen._module_var_types.get(aname, ("", False))[0] if hasattr(gen, "_module_var_types") else ""
                _is_fstring_arr = vtype.startswith(RTS.fstring_prefix) and bool(gen._get_var_dim(aname))
                if _is_fstring_arr:
                    arg_strs.append(_safe_ident(aname))
                elif (RTS.arr_prefix in vtype or RTS.arr_view_prefix in vtype or RTS.arr_prefix in mtype or
                      (gen._get_var_dim(aname) and aname not in gen._pointee_map and
                       aname not in gen._current_param_names and
                       aname not in getattr(gen, '_char_star_array_params', set()))):
                    arg_strs.append(f"{_safe_ident(aname)}.data()")
                else:
                    arg_strs.append(gen._expr_str(a))
            else:
                arg_strs.append(gen._expr_str(a))
        return f"{RTS.loc}({', '.join(arg_strs)})"


# ── Handler Registry ───────────────────────────────────────────────

class IntrinsicRegistry:
    """Maps Fortran intrinsic names to their handler instances.

    Usage:
        registry = IntrinsicRegistry()
        registry.register(ConjgHandler())
        handler = registry.find("CONJG")
        if handler and handler.can_handle(gen, node):
            result = handler.emit_expr(gen, node)
    """

    def __init__(self):
        self._handlers: dict[str, IntrinsicHandler] = {}

    def register(self, handler: IntrinsicHandler):
        """Register a handler for its intrinsic name."""
        self._handlers[handler.name.upper()] = handler

    def find(self, name: str) -> Optional[IntrinsicHandler]:
        """Find the handler registered for the given intrinsic name."""
        return self._handlers.get(name.upper())

    def register_all(self, handlers: List[IntrinsicHandler]):
        """Register multiple handlers at once."""
        for h in handlers:
            self.register(h)


# Default set of intrinsic handlers used by the generator
DEFAULT_HANDLERS: List[IntrinsicHandler] = [
    ConjgHandler(),
    CmplxHandler(),
    ReshapeHandler(),
    PresentHandler(),
    AssociatedHandler(),
    LocHandler(),
]


def create_default_registry() -> IntrinsicRegistry:
    """Create and populate a registry with the default handler set."""
    registry = IntrinsicRegistry()
    registry.register_all(DEFAULT_HANDLERS)
    return registry
