"""Offline tests for mcp_server.py: the tool/prompt/resource registry and wrapper-call plumbing.

mcp_server.py is a thin transport layer, so the failure modes are structural: a tool that calls
a wrapper method with an argument the wrapper no longer has (TypeError at call time), a tool
parameter that is silently dropped, a duplicate or empty tool description. These tests need no
network: the registry is enumerated through FastMCP, and every wrapper call inside a tool body
is parsed with `ast` and bound against the real signature with `inspect.signature(...).bind`.

Run:  uv run python tests/test_mcp_registry.py      (or: pytest -q tests)
Needs the `mcp` package (>=1.0.0,<2.0.0); pypdfium2 is imported lazily by pdf_text.
"""

import ast
import asyncio
import inspect
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import mcp_server  # noqa: E402

# Real final numbers (update together with AGENTS.md when tools are added / removed).
EXPECTED_TOOLS = 226
EXPECTED_PROMPTS = 3
EXPECTED_RESOURCES = 6          # concrete resources + resource templates

SERVER_FILE = Path(mcp_server.__file__)
NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")


# ── helpers ───────────────────────────────────────────────────

def _tools():
    return asyncio.run(mcp_server.app.list_tools())


def _tree():
    return ast.parse(SERVER_FILE.read_text(encoding="utf-8"))


def _decorator_kind(fn: ast.FunctionDef):
    """'tool' / 'resource' / 'prompt' for a function decorated with app.<kind>(...), else None."""
    for d in fn.decorator_list:
        call = d if isinstance(d, ast.Call) else None
        target = call.func if call else d
        if (isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name)
                and target.value.id == "app" and target.attr in ("tool", "resource", "prompt")):
            return target.attr
    return None


def _registered_functions(kinds=("tool", "resource")):
    return [n for n in _tree().body
            if isinstance(n, ast.FunctionDef) and _decorator_kind(n) in kinds]


def _is_wrapper_object(obj) -> bool:
    return not (obj is None or inspect.ismodule(obj) or inspect.isclass(obj)
                or inspect.isfunction(obj) or isinstance(obj, (str, int, float, tuple, list, dict)))


def _wrapper_calls(fn: ast.FunctionDef):
    """Yield (call_node, label, resolved_callable) for every call in fn's body that goes to a
    module-level wrapper instance method or to a plain function imported from a wrapper module."""
    params = {a.arg for a in (fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs)}
    local_names = set(params)
    for node in ast.walk(fn):  # local assignments shadow module names
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            local_names.add(node.id)
    for node in ast.walk(fn):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
            recv = f.value.id
            if recv in local_names:
                continue
            obj = getattr(mcp_server, recv, None)
            if _is_wrapper_object(obj):
                target = getattr(obj, f.attr, None)
                yield node, f"{recv}.{f.attr}", target, (target is None)
        elif isinstance(f, ast.Name) and f.id not in local_names:
            obj = getattr(mcp_server, f.id, None)
            if inspect.isfunction(obj) and obj.__module__ != mcp_server.__name__:
                yield node, f.id, obj, False


# ── a) registry ───────────────────────────────────────────────

def test_registry_tools_valid():
    tools = _tools()
    names = [t.name for t in tools]
    dupes = sorted({n for n in names if names.count(n) > 1})
    assert not dupes, f"duplicate tool names: {dupes}"
    bad_names = [n for n in names if not NAME_RE.match(n)]
    assert not bad_names, f"tool names must match {NAME_RE.pattern}: {bad_names}"
    short = [(t.name, len(t.description or "")) for t in tools if len((t.description or "").strip()) < 40]
    assert not short, f"descriptions missing or shorter than 40 chars: {short}"
    assert len(tools) == EXPECTED_TOOLS, f"expected {EXPECTED_TOOLS} tools, found {len(tools)}"


def test_registry_no_duplicate_function_names():
    """FastMCP silently replaces a tool registered twice; catch it in the source."""
    funcs = [n.name for n in _tree().body if isinstance(n, ast.FunctionDef) and _decorator_kind(n)]
    dupes = sorted({n for n in funcs if funcs.count(n) > 1})
    assert not dupes, f"functions defined twice in mcp_server.py: {dupes}"


def test_registry_prompts_and_resources():
    prompts = asyncio.run(mcp_server.app.list_prompts())
    assert len(prompts) == EXPECTED_PROMPTS, f"expected {EXPECTED_PROMPTS} prompts, found {len(prompts)}"
    res = asyncio.run(mcp_server.app.list_resources())
    tpl = asyncio.run(mcp_server.app.list_resource_templates())
    assert len(res) + len(tpl) == EXPECTED_RESOURCES, \
        f"expected {EXPECTED_RESOURCES} resources+templates, found {len(res)} + {len(tpl)}"


def test_instructions_cover_rules():
    ins = mcp_server.app.instructions
    for needle in ("authority_level", "blocked_for_bot_activity", "https://www.supremecourt.ge/ka/cases",
                   "id_confirmed", "name_only", "person_find", "2018-01..2020-04", "verify_citation",
                   "10 requests per minute", "5 s"):
        assert needle in ins, f"server instructions lack {needle!r}"
    for n in "7=ECHR", "6=Constitutional Court", "5=Supreme Court Grand Chamber", "1=administrative":
        assert n in ins, n


def test_no_pdf_extract_references():
    """The PDF tool is pdf_get_text; the SAO notes used a different name."""
    src = SERVER_FILE.read_text(encoding="utf-8")
    assert "pdf_extract" not in src
    names = {t.name for t in _tools()}
    assert {"pdf_get_text", "pdf_search"} <= names


# ── b) signature mapping ──────────────────────────────────────

def test_wrapper_calls_bind_to_real_signatures():
    failures = []
    checked = 0
    for fn in _registered_functions():
        for call, label, target, missing in _wrapper_calls(fn):
            if missing:
                failures.append(f"{fn.name}: {label} does not exist")
                continue
            if any(isinstance(a, ast.Starred) for a in call.args) or any(k.arg is None for k in call.keywords):
                continue  # *args / **kwargs splat: cannot be checked statically
            try:
                sig = inspect.signature(target)
            except (TypeError, ValueError):
                continue
            try:
                sig.bind(*[None] * len(call.args), **{k.arg: None for k in call.keywords})
            except TypeError as e:
                failures.append(f"{fn.name}: {label}(...) -> {e}")
            checked += 1
    assert not failures, "wrapper call mismatches:\n  " + "\n  ".join(failures)
    assert checked >= EXPECTED_TOOLS, f"only {checked} wrapper calls were checked - the walker is broken"


def test_every_tool_forwards_to_a_wrapper():
    """Every tool/resource body must reach a wrapper call (or be an explicit local dispatch)."""
    no_call = [fn.name for fn in _registered_functions()
               if not list(_wrapper_calls(fn))]
    # supreme_classifiers reads class constants only; no other tool may be wrapper-free.
    assert set(no_call) <= {"supreme_classifiers"}, f"tools without a wrapper call: {no_call}"


def test_tool_parameters_are_all_used():
    """A parameter that never appears in the body is silently dropped (the audit's worst class of bug)."""
    unused = []
    for fn in _registered_functions(("tool", "resource", "prompt")):
        params = [a.arg for a in (fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs)]
        used = {n.id for stmt in fn.body for n in ast.walk(stmt)
                if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
        for p in params:
            if p not in used:
                unused.append(f"{fn.name}({p})")
    assert not unused, f"parameters never used in the tool body: {unused}"


def test_pdf_get_text_does_not_overwrite_truncation_flag():
    src = SERVER_FILE.read_text(encoding="utf-8")
    assert 'text_truncated"] =' not in src and "text_truncated'] =" not in src


def test_matsne_has_today_never_false_no():
    class Boom:
        def has_today(self):
            raise RuntimeError("matsne down")

    orig = mcp_server.matsne
    mcp_server.matsne = Boom()
    try:
        out = mcp_server.matsne_has_today()
    finally:
        mcp_server.matsne = orig
    assert "error" in out and "published_today" not in out


def test_auditor_search_kind_defaults_and_errors_carry_the_warning(monkeypatch):
    calls = []
    monkeypatch.setattr(mcp_server.auditors, "firms", lambda *a: calls.append(("firms", a)) or {"ok": 1})
    monkeypatch.setattr(mcp_server.auditors, "auditors", lambda *a: calls.append(("auditors", a)) or {"ok": 2})
    assert mcp_server.registry_auditor_search(kind="") == {"ok": 1}          # empty = the default
    assert mcp_server.registry_auditor_search(kind=" Auditors ", name="x") == {"ok": 2}
    assert [c[0] for c in calls] == ["firms", "auditors"]
    bad = mcp_server.registry_auditor_search(kind="people")
    assert "kind must be" in bad["error"] and bad.get("warning")


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from _harness import run
    run(globals())
