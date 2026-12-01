"""Tiny stdlib test runner so every test module also runs as a plain script.

    uv run python tests/test_parsers.py      # no pytest needed
    uvx pytest -q tests                      # pytest still works

A test module ends with:

    if __name__ == "__main__":
        from _harness import run
        run(globals())

Supported: plain `test_*` functions, and functions taking a `monkeypatch`
argument (a minimal setattr/setitem/undo implementation). Exit code is 1 when
any test fails, so a silent "pass" is impossible.
"""

import inspect
import sys
import traceback


class MonkeyPatch:
    """The subset of pytest's monkeypatch fixture the tests use."""

    _MISSING = object()

    def __init__(self):
        self._undo = []

    def setattr(self, target, name, value, raising=True):
        old = getattr(target, name, self._MISSING)
        if old is self._MISSING and raising:
            raise AttributeError(f"{target!r} has no attribute {name!r}")
        self._undo.append(("attr", target, name, old))
        setattr(target, name, value)

    def setitem(self, mapping, key, value):
        self._undo.append(("item", mapping, key, mapping.get(key, self._MISSING)))
        mapping[key] = value

    def undo(self):
        for kind, target, name, old in reversed(self._undo):
            if kind == "attr":
                if old is self._MISSING:
                    delattr(target, name)
                else:
                    setattr(target, name, old)
            elif old is self._MISSING:
                del target[name]
            else:
                target[name] = old
        self._undo.clear()


def run(namespace: dict) -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    tests = [(n, f) for n, f in namespace.items() if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        mp = MonkeyPatch()
        params = inspect.signature(fn).parameters
        kwargs = {"monkeypatch": mp} if "monkeypatch" in params else {}
        try:
            fn(**kwargs)
            print(f"PASS {name}")
        except Exception:
            failed += 1
            print(f"FAIL {name}")
            traceback.print_exc()
        finally:
            mp.undo()
    print(f"\n{len(tests) - failed} passed, {failed} failed ({len(tests)} tests)")
    if not tests:
        print("ERROR: no tests collected")
        sys.exit(1)
    sys.exit(1 if failed else 0)
