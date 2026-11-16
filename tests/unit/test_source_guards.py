from src.hir.guards import GuardArena, Proof
from src.hir.semantic_values import GuardID


def test_conditional_arms_are_disjoint_and_else_closes_the_source_group():
    arena = GuardArena()
    arms = arena.choice(
        ("file", "f", "line", 4), ("epoch", 0),
        (("FEATURE",), ("OTHER",), None),
    )

    assert len(arms) == 3
    assert all(arena.disjoint(arms[i], arms[j]) is Proof.YES
               for i in range(3) for j in range(i + 1, 3))
    assert arena.equivalent(arena.or_(*arms), arena.true()) is Proof.YES


def test_macro_condition_identity_includes_source_epoch():
    arena = GuardArena()
    before = arena.atom(("file", "f", "line", 3), ("epoch", 1), ("FLAG",))
    after = arena.atom(("file", "f", "line", 8), ("epoch", 2), ("FLAG",))

    assert before != after
    assert arena.equivalent(before, after) is Proof.NO


def test_cpp_integer_conditions_fold_without_selecting_symbolic_conditions():
    arena = GuardArena()
    true_guard = arena.condition(("f", 1), ("e", 0), tuple("1 + 2 == 3"), {})
    false_guard = arena.condition(("f", 2), ("e", 0), tuple("0"), {})
    symbolic = arena.condition(("f", 3), ("e", 0), ("FEATURE",), None)

    assert true_guard == arena.true()
    assert false_guard == arena.false()
    assert symbolic not in {arena.true(), arena.false()}
    assert arena.satisfiable(symbolic) is Proof.YES


def test_cpp_short_circuit_and_signed_division_match_integer_rules():
    arena = GuardArena()
    short_circuit = arena.condition(
        ("f", 20), ("e", 0), tuple("0 && (1 / 0)"), {})
    negative_division = arena.condition(
        ("f", 21), ("e", 0), tuple("-3 / 2 == -1"), {})
    negative_remainder = arena.condition(
        ("f", 22), ("e", 0), tuple("-3 % 2 == -1"), {})
    unsafe_width = arena.condition(
        ("f", 23), ("e", 0), tuple("32768 == 32768"), {})

    assert short_circuit == arena.false()
    assert negative_division == arena.true()
    assert negative_remainder == arena.true()
    assert unsafe_width not in {arena.true(), arena.false()}


def test_defined_undefined_and_defined_zero_are_distinct():
    arena = GuardArena()
    complete_empty = {}
    defined_zero = {"FLAG": 0}
    defined_unknown_value = {"FLAG": None}
    external_unknown = None

    defined_absent = arena.condition(
        ("f", 1), ("e", 0), tuple("defined(FLAG)"), complete_empty)
    value_absent = arena.condition(
        ("f", 2), ("e", 0), ("FLAG",), complete_empty)
    defined_zero_guard = arena.condition(
        ("f", 3), ("e", 0), tuple("defined(FLAG)"), defined_zero)
    value_zero = arena.condition(
        ("f", 4), ("e", 0), ("FLAG",), defined_zero)
    external_defined = arena.condition(
        ("f", 5), ("e", 0), tuple("defined(FLAG)"), external_unknown)
    external_value = arena.condition(
        ("f", 6), ("e", 0), ("FLAG",), external_unknown)
    external_zero = arena.condition(
        ("f", 7), ("e", 0), tuple("FLAG == 0"), external_unknown)
    external_nonzero = arena.condition(
        ("f", 8), ("e", 0), tuple("FLAG != 0"), external_unknown)
    external_positive = arena.condition(
        ("f", 9), ("e", 0), tuple("FLAG > 0"), external_unknown)
    known_defined = arena.condition(
        ("f", 10), ("e", 0), tuple("defined(FLAG)"), defined_unknown_value)
    known_nonzero = arena.condition(
        ("f", 11), ("e", 0), ("FLAG",), defined_unknown_value)
    known_zero = arena.condition(
        ("f", 12), ("e", 0), tuple("FLAG == 0"), defined_unknown_value)

    assert defined_absent == arena.false()
    assert value_absent == arena.false()
    assert defined_zero_guard == arena.true()
    assert value_zero == arena.false()
    assert external_defined not in {arena.true(), arena.false()}
    assert external_value not in {arena.true(), arena.false()}
    assert external_defined != external_value
    assert arena.implies(external_value, external_defined) is Proof.YES
    assert arena.disjoint(
        external_value, arena.not_(external_defined)) is Proof.YES
    assert arena.equivalent(external_zero, arena.not_(external_value)) is Proof.YES
    assert arena.equivalent(external_nonzero, external_value) is Proof.YES
    assert arena.implies(external_positive, external_nonzero) is Proof.YES
    assert arena.implies(external_positive, external_defined) is Proof.YES
    assert arena.equivalent(external_positive, external_nonzero) is Proof.NO
    assert known_defined == arena.true()
    assert arena.equivalent(known_zero, arena.not_(known_nonzero)) is Proof.YES


def test_proof_budget_returns_unknown_instead_of_guessing():
    arena = GuardArena(max_atoms=1)
    left = arena.atom(("f", 1), ("e", 0), ("A",))
    right = arena.atom(("f", 2), ("e", 0), ("B",))
    compound = arena.and_(left, right)

    assert arena.satisfiable(compound) is Proof.UNKNOWN


def test_structural_guard_identities_do_not_need_enumeration_budget():
    arena = GuardArena(max_atoms=1)
    left = arena.atom(("f", 1), ("e", 0), ("A",))
    right = arena.atom(("f", 2), ("e", 0), ("B",))
    compound = arena.and_(left, right)

    assert arena.satisfiable(compound) is Proof.UNKNOWN
    assert arena.equivalent(compound, compound) is Proof.YES
    assert arena.disjoint(compound, arena.not_(compound)) is Proof.YES
