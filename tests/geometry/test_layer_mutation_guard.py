"""AST + runtime guards: layer dict mutations only under layer_edit / gesture.step."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from phoenix_command.gui.widgets.edit_history import (
    EditHistory,
    layer_edit,
    layer_edit_active,
    require_layer_edit,
)
from phoenix_command.gui.widgets.geo_tools import GeoWallDraft, commit_wall_draft
from tests.geometry.builders import layer_with_geometry
from tests.geometry.edit_test_helpers import temporary_edit_depth

_REPO = Path(__file__).resolve().parents[2]
_PRODUCT = _REPO / "phoenix_command"

_LAYER_ATTRS = frozenset(
    {"walls", "obstacles", "stairs", "conditions", "terrain", "geometry"}
)
_GEO_KEYS = frozenset({"walls", "bodies", "openings"})
_MUT_METHODS = frozenset(
    {
        "pop",
        "clear",
        "update",
        "setdefault",
        "popitem",
        "append",
        "extend",
        "remove",
        "insert",
    }
)

# (relative path under phoenix_command/, function name) — intentional mutators.
_ALLOWLIST: frozenset[tuple[str, str]] = frozenset(
    {
        # History apply / exception rollback (raises depth itself).
        ("gui/widgets/edit_history.py", "_set_value"),
        ("gui/widgets/edit_history.py", "restore_layer_dicts"),
        # Serialization / document load (not interactive edits).
        ("session/domains/map_state.py", "from_dict"),
        ("session/domains/map_state.py", "ensure_default_layer"),
        # Geo helpers gated by require_layer_edit at entry.
        ("gui/widgets/geo_tools.py", "ensure_layer_geometry"),
        ("gui/widgets/geo_tools.py", "commit_wall_draft"),
        ("gui/widgets/geo_tools.py", "add_rect_body"),
        ("gui/widgets/geo_tools.py", "add_opening_on_wall"),
        ("gui/widgets/geo_tools.py", "erase_geometry_near"),
        ("gui/widgets/geo_tools.py", "erase_geometry_in_hex"),
        # _paint_at_unlocked requires require_layer_edit — not allowlisted.
    }
)

_EDIT_CM_NAMES = frozenset({"layer_edit", "layers_edit", "step"})


def _call_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _chain_attrs_and_str_keys(node: ast.AST) -> tuple[set[str], set[str]]:
    """Walk Attribute/Subscript only (stop at Call — those are reads)."""
    attrs: set[str] = set()
    keys: set[str] = set()
    cur: ast.AST | None = node
    while cur is not None:
        if isinstance(cur, ast.Attribute):
            attrs.add(cur.attr)
            cur = cur.value
        elif isinstance(cur, ast.Subscript):
            sl = cur.slice
            if isinstance(sl, ast.Constant) and isinstance(sl.value, str):
                keys.add(sl.value)
            cur = cur.value
        else:
            break
    return attrs, keys


def _is_layer_container_expr(node: ast.AST, aliases: set[str]) -> bool:
    """True for layer.walls / layer.geometry['walls'] / alias — not element reads."""
    if isinstance(node, ast.Name) and node.id in aliases:
        return True
    if isinstance(node, ast.Attribute) and node.attr in _LAYER_ATTRS:
        return True
    if isinstance(node, ast.Subscript):
        sl = node.slice
        if isinstance(sl, ast.Constant) and isinstance(sl.value, str):
            if sl.value in _GEO_KEYS:
                # layer.geometry['walls'] or geo['bodies']
                base = node.value
                if isinstance(base, ast.Attribute) and base.attr == "geometry":
                    return True
                if isinstance(base, ast.Name) and base.id in aliases:
                    return True
        attrs, keys = _chain_attrs_and_str_keys(node)
        if "geometry" in attrs and (keys & _GEO_KEYS):
            return True
    return False


def _is_layer_mutation_target(node: ast.AST, aliases: set[str]) -> bool:
    if isinstance(node, ast.Name) and node.id in aliases:
        return True
    # layer.walls = {}
    if isinstance(node, ast.Attribute) and node.attr in _LAYER_ATTRS:
        return True
    # layer.walls[k].material = 'x'  (Attribute write through container)
    if isinstance(node, ast.Attribute):
        return _touches_layer_container(node.value, aliases)
    if isinstance(node, ast.Subscript):
        if _is_layer_container_expr(node.value, aliases):
            return True
        return _touches_layer_container(node, aliases)
    return False


def _touches_layer_container(node: ast.AST, aliases: set[str]) -> bool:
    cur: ast.AST | None = node
    while cur is not None:
        if _is_layer_container_expr(cur, aliases):
            return True
        if isinstance(cur, ast.Attribute):
            if cur.attr in _LAYER_ATTRS:
                return True
            cur = cur.value
        elif isinstance(cur, ast.Subscript):
            attrs, keys = _chain_attrs_and_str_keys(cur)
            if attrs & _LAYER_ATTRS or keys & _GEO_KEYS:
                return True
            cur = cur.value
        else:
            break
    return False


def _with_is_edit_cm(item: ast.withitem) -> bool:
    ctx = item.context_expr
    if isinstance(ctx, ast.Call):
        name = _call_name(ctx.func)
        if name in _EDIT_CM_NAMES:
            return True
        # self._gesture.step() / gesture.step()
        if isinstance(ctx.func, ast.Attribute) and ctx.func.attr == "step":
            return True
    if isinstance(ctx, ast.Attribute) and ctx.attr == "step":
        return True
    return False


def _first_executable_stmt(body: list[ast.stmt]) -> ast.stmt | None:
    """Skip docstring and local import statements."""
    for stmt in body:
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant):
            if isinstance(stmt.value.value, str):
                continue  # docstring
        if isinstance(stmt, (ast.Import, ast.ImportFrom)):
            continue
        return stmt
    return None


def _is_require_layer_edit_gate(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """True iff first executable stmt is require_layer_edit(...) as a bare Name call."""
    first = _first_executable_stmt(node.body)
    if first is None or not isinstance(first, ast.Expr):
        return False
    call = first.value
    if not isinstance(call, ast.Call):
        return False
    # Name only — foo.require_layer_edit() does not count.
    return isinstance(call.func, ast.Name) and call.func.id == "require_layer_edit"


class _MutationVisitor(ast.NodeVisitor):
    def __init__(self, *, rel: str, aliases_seed: set[str] | None = None) -> None:
        self.rel = rel
        self.edit_depth = 0
        self.offenders: list[str] = []
        self._fn_stack: list[str] = []
        self._fn_gated_stack: list[bool] = []
        self._alias_stack: list[set[str]] = [set(aliases_seed or ())]

    def _aliases(self) -> set[str]:
        return self._alias_stack[-1]

    def _current_fn_gated(self) -> bool:
        return bool(self._fn_gated_stack and self._fn_gated_stack[-1])

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_fn(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_fn(node)

    def _visit_fn(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        key = (self.rel.replace("\\", "/"), node.name)
        if key in _ALLOWLIST:
            return
        gated = _is_require_layer_edit_gate(node)
        # Nested defs do not inherit outer with-layer_edit depth (may run later).
        saved_depth = self.edit_depth
        self.edit_depth = 0
        self._fn_stack.append(node.name)
        self._fn_gated_stack.append(gated)
        self._alias_stack.append(set(self._aliases()))
        self.generic_visit(node)
        self._alias_stack.pop()
        self._fn_gated_stack.pop()
        self._fn_stack.pop()
        self.edit_depth = saved_depth

    def visit_Lambda(self, node: ast.Lambda) -> None:
        # Closures must not inherit outer edit_depth or require_layer_edit gate.
        saved_depth = self.edit_depth
        self.edit_depth = 0
        self._fn_stack.append("<lambda>")
        self._fn_gated_stack.append(False)
        self._alias_stack.append(set(self._aliases()))
        self.generic_visit(node)
        self._alias_stack.pop()
        self._fn_gated_stack.pop()
        self._fn_stack.pop()
        self.edit_depth = saved_depth

    def visit_With(self, node: ast.With) -> None:
        entered = sum(1 for it in node.items if _with_is_edit_cm(it))
        self.edit_depth += entered
        self.generic_visit(node)
        self.edit_depth -= entered

    def visit_AsyncWith(self, node: ast.AsyncWith) -> None:
        entered = sum(1 for it in node.items if _with_is_edit_cm(it))
        self.edit_depth += entered
        self.generic_visit(node)
        self.edit_depth -= entered

    def visit_Assign(self, node: ast.Assign) -> None:
        if self.edit_depth == 0:
            for t in node.targets:
                if _is_layer_mutation_target(t, self._aliases()):
                    self._flag(node)
                    break
        self._track_aliases(node)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if self.edit_depth == 0 and node.target is not None:
            if _is_layer_mutation_target(node.target, self._aliases()):
                self._flag(node)
        self.generic_visit(node)

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        if self.edit_depth == 0 and _is_layer_mutation_target(
            node.target, self._aliases()
        ):
            self._flag(node)
        self.generic_visit(node)

    def visit_Delete(self, node: ast.Delete) -> None:
        if self.edit_depth == 0:
            for t in node.targets:
                if _is_layer_mutation_target(t, self._aliases()):
                    self._flag(node)
                    break
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        if self.edit_depth == 0 and isinstance(node.func, ast.Attribute):
            if node.func.attr in _MUT_METHODS:
                if _is_layer_mutation_target(node.func.value, self._aliases()):
                    self._flag(node)
        self.generic_visit(node)

    def _track_aliases(self, node: ast.Assign) -> None:
        if len(node.targets) != 1 or not isinstance(node.targets[0], ast.Name):
            return
        name = node.targets[0].id
        # Only whole-container aliases: walls = layer.walls / geo['walls']
        if _is_layer_container_expr(node.value, self._aliases()):
            self._aliases().add(name)

    def _flag(self, node: ast.AST) -> None:
        # Outer function gated by first-stmt require_layer_edit — allow its body;
        # nested defs have their own gate stack entry and are still scanned.
        if self._current_fn_gated():
            return
        fn = self._fn_stack[-1] if self._fn_stack else "<module>"
        self.offenders.append(f"{self.rel}:{fn}:{getattr(node, 'lineno', '?')}")


def scan_source_for_unguarded_mutations(
    src: str, *, rel: str = "<snippet>"
) -> list[str]:
    tree = ast.parse(src)
    vis = _MutationVisitor(rel=rel)
    vis.visit(tree)
    return vis.offenders


def scan_product_tree() -> list[str]:
    offenders: list[str] = []
    for path in sorted(_PRODUCT.rglob("*.py")):
        rel = path.relative_to(_PRODUCT).as_posix()
        src = path.read_text(encoding="utf-8")
        try:
            tree = ast.parse(src)
        except SyntaxError as exc:
            offenders.append(f"{rel}:<parse>:{exc.lineno}")
            continue
        vis = _MutationVisitor(rel=rel)
        vis.visit(tree)
        offenders.extend(vis.offenders)
    return offenders


def test_ast_no_raw_layer_dict_mutations_outside_allowlist():
    offenders = scan_product_tree()
    assert not offenders, offenders


@pytest.mark.parametrize(
    "label,snippet",
    [
        (
            "direct",
            "def f(layer):\n    layer.walls[k] = w\n",
        ),
        (
            "geometry_walls",
            "def f(layer):\n    layer.geometry['walls'][k] = w\n",
        ),
        (
            "alias",
            "def f(layer):\n    walls = layer.walls\n    walls[k] = w\n",
        ),
        (
            "setdefault",
            "def f(layer):\n    layer.obstacles.setdefault(k, o)\n",
        ),
        (
            "nested_attr",
            "def f(layer):\n    layer.walls[k].material = 'x'\n",
        ),
        (
            "rebind",
            "def f(layer):\n    layer.walls = {}\n",
        ),
        (
            "popitem",
            "def f(layer):\n    layer.terrain.popitem()\n",
        ),
        (
            "assign_pop",
            "def f(layer):\n    x = layer.walls.pop(k)\n",
        ),
        (
            "delete_key",
            "def f(layer):\n    del layer.conditions[k]\n",
        ),
        (
            "geo_bodies_alias",
            "def f(layer):\n    bodies = layer.geometry['bodies']\n    bodies[k] = b\n",
        ),
        # BUG-2026-12-09-04: gate must be first executable stmt (probe_guard negatives).
        (
            "gate_after_mutation",
            "def f(layer):\n    layer.walls[k]=w\n    require_layer_edit(action='x')\n",
        ),
        (
            "gate_in_dead_branch",
            "def f(layer):\n    if False:\n        require_layer_edit(action='x')\n"
            "    layer.walls[k]=w\n",
        ),
        (
            "gate_in_one_branch",
            "def f(layer,c):\n    if c:\n        require_layer_edit(action='x')\n"
            "    layer.walls[k]=w\n",
        ),
        (
            "gate_in_nested_def_only",
            "def f(layer):\n    def g():\n        require_layer_edit(action='x')\n"
            "    layer.walls[k]=w\n",
        ),
        (
            "gate_in_lambda_only",
            "def f(layer):\n    h=lambda: require_layer_edit(action='x')\n"
            "    layer.walls[k]=w\n",
        ),
        (
            "gate_in_try_except_pass",
            "def f(layer):\n    try:\n        require_layer_edit(action='x')\n"
            "    except Exception:\n        pass\n    layer.walls[k]=w\n",
        ),
        (
            "gate_attr_other_module",
            "def f(layer):\n    foo.require_layer_edit()\n    layer.walls[k]=w\n",
        ),
        (
            "nested_def_mutates_outer_gated",
            "def f(layer):\n    require_layer_edit(action='x')\n"
            "    def g():\n        layer.walls[k]=w\n    return g\n",
        ),
        (
            "lambda_mutates_inside_gated_fn",
            "def f(layer):\n    require_layer_edit(action='x')\n"
            "    h=lambda: layer.walls.pop(k)\n",
        ),
        (
            "nested_def_mutates_inside_layer_edit_with",
            "def f(layer, hist, tok):\n"
            "    with layer_edit(hist, layer, tok, 'x'):\n"
            "        def g():\n            layer.walls[k]=w\n"
            "        return g\n",
        ),
        (
            "lambda_mutates_inside_layer_edit_with",
            "def f(layer, hist, tok):\n"
            "    with layer_edit(hist, layer, tok, 'x'):\n"
            "        h=lambda: layer.walls.pop(k)\n",
        ),
        (
            "gate_after_loop_mutation",
            "def f(layer):\n    for k in ks:\n        layer.walls.pop(k)\n"
            "    require_layer_edit(action='x')\n",
        ),
    ],
)
def test_guard_catches_patterns(label, snippet):
    offenders = scan_source_for_unguarded_mutations(snippet, rel=f"probe/{label}.py")
    assert offenders, f"expected catch for {label}: {snippet!r}"


@pytest.mark.parametrize(
    "label,snippet",
    [
        (
            "gate_first_then_mutate",
            "def f(layer):\n    require_layer_edit(action='x')\n    layer.walls[k]=w\n",
        ),
        (
            "gate_after_docstring_and_local_import",
            "def f(layer):\n    \"\"\"doc\"\"\"\n"
            "    from phoenix_command.gui.widgets.edit_history import require_layer_edit\n"
            "    require_layer_edit(action='x')\n    layer.walls[k]=w\n",
        ),
        (
            "nested_def_own_gate_ok",
            "def f(layer):\n    require_layer_edit(action='x')\n"
            "    def g(layer):\n        require_layer_edit(action='y')\n"
            "        layer.walls[k]=w\n",
        ),
    ],
)
def test_guard_accepts_first_stmt_gate(label, snippet):
    offenders = scan_source_for_unguarded_mutations(snippet, rel=f"probe/{label}.py")
    assert not offenders, f"false positive for {label}: {offenders}"


def test_guard_mutation_after_with_block_fails():
    src = (
        "def f(layer, h):\n"
        "    with layer_edit(h, layer, 't', 'x'):\n"
        "        layer.walls[k] = w\n"
        "    layer.walls[k2] = w2\n"
    )
    offenders = scan_source_for_unguarded_mutations(src, rel="probe/after_with.py")
    # Only the mutation after the with-block is unguarded.
    assert offenders == ["probe/after_with.py:f:4"]


def test_guard_scans_session_and_simulations(tmp_path, monkeypatch):
    """Fixture offender under session/ must be reported by product scan."""
    fake = _PRODUCT / "session" / "_guard_probe_tmp.py"
    fake.write_text(
        "def bad(layer):\n    layer.walls['0,0:0'] = None\n",
        encoding="utf-8",
    )
    try:
        offenders = scan_product_tree()
        assert any("_guard_probe_tmp.py:bad:" in o for o in offenders)
    finally:
        fake.unlink(missing_ok=True)


def test_no_temporary_edit_depth_in_product():
    hits = []
    for path in _PRODUCT.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "temporary_edit_depth" in text:
            hits.append(path.relative_to(_PRODUCT).as_posix())
    assert hits == [], hits


def test_paint_at_unlocked_not_in_allowlist():
    assert (
        "gui/widgets/hex_map_view.py",
        "_paint_at_unlocked",
    ) not in _ALLOWLIST


def test_legacy_restore_helpers_removed_or_guarded():
    import phoenix_command.gui.widgets.geo_tools as gt

    for name in (
        "restore_layer_geometry",
        "restore_layer_edit",
        "removed_edit_delta",
        "apply_removed_edit_delta",
    ):
        assert not hasattr(gt, name), name


def test_runtime_helper_requires_layer_edit():
    layer = layer_with_geometry(layer_id="L")
    draft = GeoWallDraft()
    draft.add_point(0.0, 0.0)
    draft.add_point(10.0, 0.0)
    with pytest.raises(RuntimeError):
        commit_wall_draft(layer, draft)
    h = EditHistory()
    with layer_edit(h, layer, "tok", "geo"):
        wall = commit_wall_draft(layer, draft)
    assert wall is not None


def test_require_layer_edit_flag():
    with pytest.raises(RuntimeError):
        require_layer_edit()
    with temporary_edit_depth():
        require_layer_edit()
    assert layer_edit_active() is False
