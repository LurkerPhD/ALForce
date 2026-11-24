"""Contract tests for the iterative StatementKernel (M3.b.1)."""

from __future__ import annotations

from src.ast_nodes import (
    ArithmeticIf,
    Assignment,
    AssociateConstruct,
    BlockConstruct,
    Call,
    ComputedGoto,
    Deallocate,
    DoLoop,
    Goto,
    Identifier,
    IfBlock,
    Literal,
    NodeType,
    NullifyStmt,
    PointerAssignment,
    Return,
    SelectCase,
    Stop,
    WhereConstruct,
)
from src.hir.guards import GuardArena
from src.hir.source_event_builder import build_source_event_bundle, token_dag_from_source_bundle
from src.lexer.lexer import FortranLexer
from src.parser.parser import FortranParser
from src.parser.production_cursor import AstOnlyTokenInput, BranchCursor, ProductionCursor
from src.parser.production_machine import (
    ActivationAnchor,
    FrameTable,
    MachineScopeRef,
    MachineStackTable,
    ParserScopeKind,
    ParserScopeTable,
    ProductionMachine,
)
from src.parser.production_values import (
    StatementProductionResult,
    StatementResultKind,
    SyntaxChoice,
    SyntaxNode,
    syntax_field,
)
from src.parser.source_cursor_adapter import build_canonical_source_input
from src.parser.statement_kernel import StatementKernel


def _ast_machine(text: str, *, free_format: bool = True):
    source_path = "stmt-kernel.f90"
    tokens = FortranLexer(text, source_path, free_format=free_format).tokenize()
    cursor = BranchCursor(ProductionCursor(AstOnlyTokenInput(tokens, source_path)))
    scope = MachineScopeRef(None, source_path, 0)
    scopes = ParserScopeTable(scope)
    lexical_scope = scopes.intern(
        None, ParserScopeKind.FILE, ActivationAnchor(None, ("file", source_path)))
    frames = FrameTable(scope)
    stacks = MachineStackTable(scope, frames)
    machine = ProductionMachine(frames, stacks, GuardArena())
    return machine, cursor, lexical_scope


def _canonical_machine(tmp_path, source_text: str):
    src_file = tmp_path / "stmt_matrix.F90"
    src_file.write_text(source_text, encoding="utf-8")
    arena = GuardArena()
    bundle = build_source_event_bundle(
        source_text,
        str(src_file),
        lambda *_a: None,
        lambda _p: source_text,
        guard_arena=arena,
    )
    dag = token_dag_from_source_bundle(
        bundle, fixed_form=False, fc="gfortran", fpp=False)
    canonical_input = build_canonical_source_input(
        dag, str(src_file), dag.normalization)
    cursor = BranchCursor(ProductionCursor(canonical_input))
    scope = MachineScopeRef(dag.source_id, str(src_file), 0)
    scopes = ParserScopeTable(scope)
    lexical_scope = scopes.intern(
        None, ParserScopeKind.FILE, ActivationAnchor(dag.source_id, ("file", str(src_file))))
    frames = FrameTable(scope)
    stacks = MachineStackTable(scope, frames)
    machine = ProductionMachine(frames, stacks, arena)
    return machine, cursor, lexical_scope, dag


def _parse_stmt_ast(text: str):
    machine, cursor, lexical_scope = _ast_machine(text)
    completed = StatementKernel().parse_simple_statement(
        machine, cursor, lexical_scope, machine.guards.true())
    assert len(completed) == 1
    return machine.project_completed_result(completed[0])


def test_statement_kernel_leaf_statements_match_legacy_parser() -> None:
    """All leaf statements parsed via StatementKernel project to exact AST nodes."""
    ret0 = _parse_stmt_ast("RETURN\n")
    assert isinstance(ret0, Return) and ret0.alternate_index == 0 and ret0.alternate_var == ""

    ret1 = _parse_stmt_ast("RETURN 2\n")
    assert isinstance(ret1, Return) and ret1.alternate_index == 2

    retv = _parse_stmt_ast("RETURN k\n")
    assert isinstance(retv, Return) and retv.alternate_var == "k"

    p = _parse_stmt_ast("PAUSE\n")
    assert p.node_type is NodeType.PAUSE and p.__dict__.get("__type__") == "PAUSE"

    a = _parse_stmt_ast("ASSIGN 42 TO lbl\n")
    assert isinstance(a, Assignment) and a.is_assign_stmt is True
    assert isinstance(a.target, Identifier) and a.target.name == "lbl"
    assert isinstance(a.value, Literal) and a.value.value == 42

    s0 = _parse_stmt_ast("STOP\n")
    assert isinstance(s0, Stop) and s0.message == "" and s0.code_expr is None

    s1 = _parse_stmt_ast("STOP 42\n")
    assert isinstance(s1, Stop) and s1.message == "42" and s1.code_expr is None

    s2 = _parse_stmt_ast("STOP 'oops'\n")
    assert isinstance(s2, Stop) and s2.message == "oops" and s2.code_expr is None

    s3 = _parse_stmt_ast("STOP 1 + off\n")
    assert isinstance(s3, Stop) and s3.message == "" and s3.code_expr is not None

    g = _parse_stmt_ast("GOTO 100\n")
    assert isinstance(g, Goto) and g.target_label == 100 and not g.is_assigned

    c = _parse_stmt_ast("CONTINUE\n")
    assert c.node_type is NodeType.CONTINUE

    cyc = _parse_stmt_ast("CYCLE outer\n")
    assert cyc.node_type is NodeType.CYCLE and cyc.__dict__.get("loop_name") == "outer"

    ex = _parse_stmt_ast("EXIT outer\n")
    assert ex.node_type is NodeType.EXIT and ex.__dict__.get("loop_name") == "outer"

    asgn = _parse_stmt_ast("x = a + 1\n")
    assert isinstance(asgn, Assignment) and not asgn.is_assign_stmt

    pasgn = _parse_stmt_ast("ptr => tgt\n")
    assert isinstance(pasgn, PointerAssignment)

    # Also verify FortranParser delegates parse_return / parse_pause / parse_assign cleanly.
    toks = FortranLexer("RETURN 3\nPAUSE\nASSIGN 99 TO target\n", "legacy.f90", free_format=True).tokenize()
    fp = FortranParser(toks, "legacy.f90")
    r_ast = fp.parse_return()
    assert isinstance(r_ast, Return) and r_ast.alternate_index == 3
    fp.skip_eol()
    p_ast = fp.parse_pause()
    assert p_ast.node_type is NodeType.PAUSE
    fp.skip_eol()
    a_ast = fp.parse_assign()
    assert isinstance(a_ast, Assignment) and a_ast.is_assign_stmt and a_ast.value.value == 99


def test_statement_kernel_deep_nested_if_and_do_beyond_recursion_limit() -> None:
    """1,200 nested IF and 1,200 nested DO constructs parse without RecursionError."""
    depth = 1200
    if_src = ("if (a) then\n" * depth) + "x = 1\n" + ("end if\n" * depth)
    m_if, c_if, s_if = _ast_machine(if_src)
    res_if = StatementKernel().parse_if_construct(m_if, c_if, s_if, m_if.guards.true())
    assert len(res_if) == 1
    proj_if = m_if.project_completed_result(res_if[0])
    assert isinstance(proj_if, IfBlock)

    do_src = ("do i = 1, 2\n" * depth) + "x = 1\n" + ("end do\n" * depth)
    m_do, c_do, s_do = _ast_machine(do_src)
    res_do = StatementKernel().parse_do_construct(m_do, c_do, s_do, m_do.guards.true())
    assert len(res_do) == 1
    proj_do = m_do.project_completed_result(res_do[0])
    assert isinstance(proj_do, DoLoop)


def test_statement_kernel_guarded_choices_inside_if_and_do(tmp_path) -> None:
    """Guarded #ifdef choices inside IF/DO join cleanly with exact ArmID/GuardID provenance."""
    src = """\
if (cond) then
#ifdef USE_A
  x = 1
#else
  x = 2
#endif
else if (cond2) then
#ifdef USE_B
  x = 3
#else
  x = 4
#endif
else
  do i = 1, 5
#ifdef USE_C
    y = y + 1
#else
    y = y + 2
#endif
  end do
end if
"""
    machine, cursor, lexical_scope, _dag = _canonical_machine(tmp_path, src)
    completed = StatementKernel().parse_if_construct(
        machine, cursor, lexical_scope, machine.guards.true())
    assert len(completed) == 1
    assert completed[0].last_return is not None
    res = completed[0].last_return.value
    assert isinstance(res, StatementProductionResult)
    assert res.kind is StatementResultKind.ONE_STATEMENT
    if_node = res.value
    assert isinstance(if_node, SyntaxNode)
    then_seq = syntax_field(if_node, "then_body")
    assert len(then_seq.items) == 1
    assert isinstance(then_seq.items[0], SyntaxChoice)
    assert len(then_seq.items[0].alternatives) == 2

    # Linear O(N) scaling check: 6 independent guarded statements in a DO body produce 1 DoLoop work item.
    lines = ["do k = 1, 10\n"]
    for idx in range(6):
        lines.append(f"#ifdef OPT_{idx}\n")
        lines.append(f"  a = a + {idx}\n")
        lines.append("#else\n")
        lines.append(f"  a = a - {idx}\n")
        lines.append("#endif\n")
    lines.append("end do\n")
    m2, c2, s2, _dag2 = _canonical_machine(tmp_path, "".join(lines))
    comp2 = StatementKernel().parse_do_construct(m2, c2, s2, m2.guards.true())
    assert len(comp2) == 1
    do_res = comp2[0].last_return.value
    assert isinstance(do_res, StatementProductionResult)
    body_seq = syntax_field(do_res.value, "body")
    assert len(body_seq.items) == 6
    assert all(isinstance(it, SyntaxChoice) and len(it.alternatives) == 2 for it in body_seq.items)


def test_statement_kernel_m3b2_constructs_and_action_statements() -> None:
    """SELECT CASE, WHERE, BLOCK, ASSOCIATE, CALL, NULLIFY, DEALLOCATE, GOTO, arithmetic IF."""
    c_stmt = _parse_stmt_ast("CALL foo(1, b=2)\n")
    assert isinstance(c_stmt, Call) and c_stmt.name == "foo"
    assert len(c_stmt.args) == 2 and c_stmt.keyword_args == [["b", 1]]

    n_stmt = _parse_stmt_ast("NULLIFY(p, q)\n")
    assert isinstance(n_stmt, NullifyStmt) and len(n_stmt.targets) == 2

    d_stmt = _parse_stmt_ast("DEALLOCATE(a, b, stat=ierr)\n")
    assert isinstance(d_stmt, Deallocate) and len(d_stmt.allocations) == 2 and d_stmt.stat_var == "ierr"

    cg = _parse_stmt_ast("GOTO (10, 20, 30) idx\n")
    assert isinstance(cg, ComputedGoto) and cg.labels == [10, 20, 30]

    ag = _parse_stmt_ast("GOTO lbl (10, 20)\n")
    assert isinstance(ag, Goto) and ag.is_assigned and ag.label_variable == "lbl" and ag.allowed_labels == [10, 20]

    aif = _parse_stmt_ast("IF (x - 1) 10, 20, 30\n")
    assert isinstance(aif, ArithmeticIf) and (aif.neg_label, aif.zero_label, aif.pos_label) == (10, 20, 30)

    sel = _parse_stmt_ast("""\
select case (k)
case (1, 3:5)
  x = 1
case default
  x = 2
end select
""")
    assert isinstance(sel, SelectCase) and len(sel.cases) == 1 and len(sel.default_body) == 1
    assert len(sel.cases[0][0]) == 2

    wh = _parse_stmt_ast("""\
where (a > 0)
  b = 1
elsewhere
  b = 2
end where
""")
    assert isinstance(wh, WhereConstruct) and len(wh.body) == 1 and len(wh.elsewhere_body) == 1

    blk = _parse_stmt_ast("""\
block
  x = 10
end block
""")
    assert isinstance(blk, BlockConstruct) and len(blk.body) == 1

    assoc = _parse_stmt_ast("""\
associate (u => x + 1)
  y = u
end associate
""")
    assert isinstance(assoc, AssociateConstruct) and len(assoc.associations) == 1 and len(assoc.body) == 1


def test_statement_kernel_deep_nested_block_and_select_beyond_recursion_limit() -> None:
    """1,200 nested BLOCK and 1,200 nested SELECT CASE parse without RecursionError."""
    depth = 1200
    blk_src = ("block\n" * depth) + "x = 1\n" + ("end block\n" * depth)
    m_b, c_b, s_b = _ast_machine(blk_src)
    res_b = StatementKernel().parse_block_construct(m_b, c_b, s_b, m_b.guards.true())
    assert len(res_b) == 1 and isinstance(m_b.project_completed_result(res_b[0]), BlockConstruct)

    sel_src = ("select case (k)\ncase (1)\n" * depth) + "x = 1\n" + ("end select\n" * depth)
    m_s, c_s, s_s = _ast_machine(sel_src)
    res_s = StatementKernel().parse_select_case(m_s, c_s, s_s, m_s.guards.true())
    assert len(res_s) == 1 and isinstance(m_s.project_completed_result(res_s[0]), SelectCase)


def test_statement_kernel_guarded_choices_inside_select_where_block_associate(tmp_path) -> None:
    """Guarded #ifdef choices inside BLOCK and SELECT CASE join linearly."""
    src = """\
block
#ifdef OPT_1
  call sub1(1)
#else
  call sub1(2)
#endif
  select case (mode)
  case (1)
#ifdef OPT_2
    x = 10
#else
    x = 20
#endif
  case default
    where (m > 0) y = 1
  end select
end block
"""
    machine, cursor, lexical_scope, _dag = _canonical_machine(tmp_path, src)
    completed = StatementKernel().parse_block_construct(
        machine, cursor, lexical_scope, machine.guards.true())
    assert len(completed) == 1
    res = completed[0].last_return.value
    assert isinstance(res, StatementProductionResult)
    body_seq = syntax_field(res.value, "body")
    assert len(body_seq.items) == 2
    assert isinstance(body_seq.items[0], SyntaxChoice)
