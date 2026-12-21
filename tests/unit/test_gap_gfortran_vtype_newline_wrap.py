"""Minimal unit test for gfortran .mod vtype header newline wrapping.

gfortran wraps .mod symbol records across lines. When a wrap lands between
``((`` and ``DERIVED`` in a ``__vtype_<unique_name>`` entry, e.g.::

    295 '__vtype_tblite_xtb_gfn2_Gfn2_h0spec' 'tblite_xtb_gfn2' '' 1 ((
    DERIVED UNKNOWN-INTENT UNKNOWN-PROC UNKNOWN UNKNOWN 0 0 VTYPE) ((2550
    '_hash' ...

``gfortran_vtype_components`` fails to match and returns ``None``. That omits
``poly_gfortran_binding_order<::gfn2_h0spec>`` from the generated header, so
``poly_gfortran_synth_vtab`` falls back to parent-vtable matching and places
abstract deferred slots in declaration order instead of gfortran's slot order.
In tblite, calling ``spec%get_shpoly`` from native ``new_hamiltonian`` then
dispatches to ``tblite_xtb_gfn2::get_hscale`` with a rank-2 array and crashes
with SIGSEGV.
"""

from alforce.abi.gfortran_vtab import gfortran_vtype_components


def test_gfortran_vtype_components_matches_newline_before_derived():
    mod_text = (
        "295 '__vtype_tblite_xtb_gfn2_Gfn2_h0spec' 'tblite_xtb_gfn2' '' 1 ((\n"
        "DERIVED UNKNOWN-INTENT UNKNOWN-PROC UNKNOWN UNKNOWN 0 0 VTYPE) ((2550\n"
        "'_hash' (INTEGER 4 0 0 0 INTEGER ()) () () () () PRIVATE)\n"
        "(2551 '_size' (INTEGER 8 0 0 0 INTEGER ()) () () () () PRIVATE)\n"
        "(2552 '_extends' (DERIVED 299 0 0 0 DERIVED ()) () () () () PRIVATE)\n"
        "(2553 '_def_init' (DERIVED 3 0 0 0 DERIVED ()) () () () () PRIVATE)\n"
        "(2554 '_copy' (UNKNOWN 0 2555 0 0 UNKNOWN ()) () () () () PRIVATE)\n"
        "(2556 '_final' (UNKNOWN 0 2557 0 0 UNKNOWN ()) () () () () PRIVATE)\n"
        "(2558 '_deallocate' (UNKNOWN 0 0 0 0 UNKNOWN ()) () () () () PRIVATE)\n"
        "(2559 'get_cnshift' (UNKNOWN 0 8 0 0 UNKNOWN ()) () () () () PRIVATE)\n"
        "(2560 'get_hscale' (UNKNOWN 0 9 0 0 UNKNOWN ()) () () () () PRIVATE)\n"
        "(2561 'get_shpoly' (UNKNOWN 0 10 0 0 UNKNOWN ()) () () () () PRIVATE)\n"
        "(2562 'get_selfenergy' (UNKNOWN 0 11 0 0 UNKNOWN ()) () () () () PRIVATE)\n"
        ") PUBLIC ())"
    )

    comps = gfortran_vtype_components(mod_text, "tblite_xtb_gfn2_Gfn2_h0spec")
    assert comps == (
        "get_cnshift",
        "get_hscale",
        "get_shpoly",
        "get_selfenergy",
    )
