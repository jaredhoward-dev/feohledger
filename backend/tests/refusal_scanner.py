"""Which HTTP statuses a route refuses with, read from the source (no database).

Used by ``test_refusal_declarations.py`` (decisions §960, §993, §1007). ``statuses_of``
starts at a function and evaluates every ``raise`` that can leave it, following

* functions defined in the SAME module that it calls or passes along, nested
  functions, and the methods of same-module classes it builds, transitively,
  with each call's own arguments bound (``_refuse(409, ...)``);
* ONE call out of that module, to a function of any other ``app`` module
  (``services.review.approve_invoice``, ``tenant.ensure_in_entity_scope``), read
  with its own module's helpers; a call it makes to a third module is not read;
* a ``raise build()`` or ``raise refusal.http()`` into whatever function built
  the exception, in any ``app`` module;
* a status held in a constant, a literal, a parameter, a conditional, a dict of
  literals, or a local variable assigned from any of those.

A ``try`` whose handler catches ``HTTPException`` and does not re-raise keeps
its body's refusals in. What cannot be resolved comes back as a string,
``"<module>.<function>: <expression>"``, never as silence.
"""

from __future__ import annotations

import ast
import importlib
import inspect
import re
import textwrap
import types
from collections.abc import Callable, Iterable
from functools import cache
from typing import Any

from starlette.exceptions import HTTPException

from app.api.refusals import ActionRefusal

#: A status, or the place and expression that could not be resolved to one.
Status = int | str
Found = frozenset[Status]

NOTHING: Found = frozenset()
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_STATUS_ATTRS = frozenset({"status_code", "http_status"})
_UNREADABLE = object()
#: What each function body declares, read once per function.
_COLLECTED: dict[ast.AST, tuple[dict, dict, dict]] = {}
#: Results that depended on no argument, so any call gives the same answer.
_SETTLED: dict[tuple[str, ast.AST, bool], frozenset[Status]] = {}


@cache
def _tree(fn: Callable[..., Any]) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    try:
        tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
    except (OSError, TypeError, SyntaxError):
        return None
    node = tree.body[0]
    return node if isinstance(node, _FUNCTIONS) else None


def _own_nodes(body: Iterable[ast.AST]) -> Iterable[ast.AST]:
    """Every node under ``body``, not entering nested functions or classes."""
    stack = list(body)
    while stack:
        node = stack.pop()
        yield node
        if isinstance(node, (*_FUNCTIONS, ast.ClassDef)):
            continue
        stack.extend(ast.iter_child_nodes(node))


class _Scope:
    """One function being read: its names, and what its caller passed."""

    def __init__(
        self,
        node: ast.FunctionDef | ast.AsyncFunctionDef,
        module: dict[str, Any],
        label: str,
        parent: _Scope | None = None,
        home: bool = True,
    ) -> None:
        self.node = node
        #: Still in the module reading started in, so one call out is followed.
        self.home = home
        self.module = module
        self.label = label
        self.parent = parent
        a = node.args
        self.positional = [p.arg for p in (*a.posonlyargs, *a.args)]
        self.params = {*self.positional, *(p.arg for p in a.kwonlyargs)}
        self.params |= {p.arg for p in (a.vararg, a.kwarg) if p is not None}
        #: param -> (argument, the scope it is read in)
        self.bound: dict[str, tuple[ast.expr, _Scope]] = {}
        #: ``defs``: nested functions. ``locals``: name -> each value it is given:
        #: (expression, tuple index | None), (except handler, its ``try``), or
        #: ``None`` when unreadable. ``imports``: imported inside the function.
        self.defs: dict[str, ast.FunctionDef | ast.AsyncFunctionDef]
        self.locals: dict[str, list[Any]]
        self.imports: dict[str, Any]
        if node in _COLLECTED:
            self.defs, self.locals, self.imports = _COLLECTED[node]
        else:
            self.defs, self.locals, self.imports = _COLLECTED[node] = {}, {}, {}
            self._collect(node.body)

    def _collect(self, body: Iterable[ast.AST]) -> None:
        for n in _own_nodes(body):
            if isinstance(n, _FUNCTIONS):
                self.defs[n.name] = n
                outer = {x for s in ast.walk(n) if isinstance(s, ast.Nonlocal) for x in s.names}
                if outer:
                    inner = _Scope(n, self.module, self.label, self, self.home)
                    for name in outer:
                        self.locals.setdefault(name, []).extend(inner.locals.get(name, []))
            elif isinstance(n, (ast.Import, ast.ImportFrom)):
                self._import(n)
            elif isinstance(n, ast.Assign):
                for target in n.targets:
                    self._assign(target, n.value)
            elif isinstance(n, ast.AnnAssign) and n.value is not None:
                self._assign(n.target, n.value)
            elif isinstance(n, ast.NamedExpr):
                self._assign(n.target, n.value)
            elif isinstance(n, ast.AugAssign):
                self._opaque(n.target)
            elif isinstance(n, (ast.For, ast.AsyncFor, ast.comprehension)):
                if isinstance(n.iter, (ast.Tuple, ast.List)):
                    for item in n.iter.elts:
                        self._assign(n.target, item)
                else:
                    self._opaque(n.target)
            elif isinstance(n, ast.withitem) and n.optional_vars is not None:
                self._opaque(n.optional_vars)
            elif isinstance(n, ast.Try):
                for handler in n.handlers:
                    if handler.name:
                        self.locals.setdefault(handler.name, []).append((handler, n))

    def _import(self, node: ast.Import | ast.ImportFrom) -> None:
        for alias in node.names:
            if isinstance(node, ast.Import):
                name = alias.asname or alias.name.split(".")[0]
                self.imports[name] = importlib.import_module(alias.name if alias.asname else name)
                continue
            source = importlib.import_module(node.module or "")
            found = getattr(source, alias.name, None)
            if found is None:  # a submodule nothing has imported yet
                found = importlib.import_module(f"{node.module}.{alias.name}")
            self.imports[alias.asname or alias.name] = found

    def _assign(self, target: ast.expr, value: ast.expr) -> None:
        if isinstance(target, ast.Name):
            self.locals.setdefault(target.id, []).append((value, None))
        elif isinstance(target, (ast.Tuple, ast.List)):
            for i, item in enumerate(target.elts):
                if isinstance(item, ast.Name):
                    self.locals.setdefault(item.id, []).append((value, i))

    def _opaque(self, target: ast.expr) -> None:
        for n in ast.walk(target):
            if isinstance(n, ast.Name):
                self.locals.setdefault(n.id, []).append(None)

    def owner(self, name: str) -> _Scope | None:
        """The scope, this one or an enclosing one, where ``name`` is local."""
        scope: _Scope | None = self
        while scope is not None:
            if name in scope.locals or name in scope.params or name in scope.defs:
                return scope
            scope = scope.parent
        return None

    def bind(self, call: ast.Call, caller: _Scope) -> None:
        a = self.node.args
        names = self.positional[1:] if self.positional[:1] == ["self"] else self.positional
        starred = any(isinstance(x, ast.Starred) for x in call.args)
        if not starred:
            for name, arg in zip(names, call.args, strict=False):
                self.bound[name] = (arg, caller)
        passed = set(self.bound)
        for keyword in call.keywords:
            if keyword.arg in self.params:
                self.bound[keyword.arg] = (keyword.value, caller)
                passed.add(keyword.arg)
        if starred or any(k.arg is None for k in call.keywords):
            return  # an omitted argument may be inside the star: leave it unbound
        with_default = self.positional[len(self.positional) - len(a.defaults) :]
        defaults = [*zip(with_default, a.defaults, strict=True)]
        defaults += [
            (p.arg, d) for p, d in zip(a.kwonlyargs, a.kw_defaults, strict=True) if d is not None
        ]
        for name, default in defaults:
            if name not in passed:
                self.bound[name] = (default, self)

    def static(self, expr: ast.expr) -> Any:
        """The module-level object ``expr`` names (``status.HTTP_409_CONFLICT``)."""
        if isinstance(expr, ast.Name):
            if self.owner(expr.id) is not None:
                return self._local_import(expr.id)
            if expr.id in self.module:
                return self.module[expr.id]
            builtins = self.module.get("__builtins__", {})
            table = builtins if isinstance(builtins, dict) else vars(builtins)
            return table.get(expr.id, self._local_import(expr.id))
        if isinstance(expr, ast.Attribute):
            base = self.static(expr.value)
            if isinstance(base, (types.ModuleType, type)):
                return getattr(base, expr.attr, _UNREADABLE)
        return _UNREADABLE

    def _local_import(self, name: str) -> Any:
        """A name bound by ``from app.x import y`` inside the function."""
        scope: _Scope | None = self
        while scope is not None:
            if name in scope.imports:
                return scope.imports[name]
            scope = scope.parent
        return _UNREADABLE


class _Reader:
    def __init__(self) -> None:
        self.active: set[Any] = set()
        #: Counts the arguments read and the cycles cut: a result reached
        #: without either holds for every caller and is kept in ``_SETTLED``.
        self.particular = 0

    # -- functions -------------------------------------------------------

    def enter(
        self, target: Any, caller: _Scope | None = None, call: ast.Call | None = None
    ) -> _Scope | None:
        """A scope for ``target``: a function object, or a nested ``def``."""
        if isinstance(target, _FUNCTIONS):
            assert caller is not None
            home = caller.owner(target.name) or caller
            scope = _Scope(target, home.module, f"{home.label}.{target.name}", home, home.home)
        else:
            fn = inspect.unwrap(target)
            node = _tree(fn)
            if node is None:
                return None
            label = f"{fn.__module__}.{fn.__qualname__}"
            near = caller is None or (caller.home and caller.module is fn.__globals__)
            scope = _Scope(node, fn.__globals__, label, home=near)
        if call is not None and caller is not None:
            scope.bind(call, caller)
        return scope

    def raises(self, scope: _Scope | None) -> Found:
        """Every status ``scope``'s function can refuse with."""
        if scope is None:
            return NOTHING
        return self.once("raises", scope, lambda: self.block(scope.node.body, scope))

    def returned(self, scope: _Scope | None, read: Callable[..., Found], unread: str) -> Found:
        """What ``read`` makes of every value ``scope``'s function returns."""
        if scope is None:
            return frozenset({unread})
        return self.once(
            f"returns {read.__name__}",
            scope,
            lambda: NOTHING.union(
                *(
                    read(n.value, scope)
                    for n in _own_nodes(scope.node.body)
                    if isinstance(n, ast.Return) and n.value is not None
                )
            ),
        )

    def once(self, what: str, scope: _Scope, work: Callable[[], Found]) -> Found:
        key = (what, scope.node, scope.home)
        if key in _SETTLED:
            return _SETTLED[key]
        if key in self.active:
            self.particular += 1
            return NOTHING
        self.active.add(key)
        before = self.particular
        try:
            found = work()
        finally:
            self.active.discard(key)
        if self.particular == before:
            _SETTLED[key] = found
        return found

    def callee(self, func: ast.expr, scope: _Scope) -> Any:
        if isinstance(func, ast.Name):
            home = scope.owner(func.id)
            if home is not None and func.id in home.defs:
                return home.defs[func.id]
            if home is not None and func.id in home.bound and func.id not in home.locals:
                self.particular += 1
                value, where = home.bound[func.id]
                return where.static(value)
        return scope.static(func)

    # -- statements ------------------------------------------------------

    def block(self, body: Iterable[ast.AST], scope: _Scope) -> Found:
        found: set[Status] = set()
        for node in body:
            found |= self.visit(node, scope)
        return frozenset(found)

    def visit(self, node: ast.AST, scope: _Scope) -> Found:
        if isinstance(node, (*_FUNCTIONS, ast.ClassDef)):
            return NOTHING  # read when it is referenced
        if isinstance(node, (ast.Try, ast.TryStar)):
            rest = self.block([*node.handlers, *node.orelse, *node.finalbody], scope)
            caught = self.catcher(node, scope)
            if caught is not None and not self.reraises(caught):
                return rest
            return rest | self.block(node.body, scope)
        found: set[Status] = set()
        if isinstance(node, ast.Raise) and node.exc is not None:
            found |= self.exception(node.exc, scope)
        call = node if isinstance(node, ast.Call) else None
        reference = call.func if call is not None else node
        if isinstance(reference, (ast.Name, ast.Attribute)):
            target = self.callee(reference, scope)
            if self.followed(target, scope):
                if isinstance(target, type):
                    for member in vars(target).values():
                        if inspect.isfunction(member):
                            found |= self.raises(self.enter(member, scope))
                else:
                    found |= self.raises(self.enter(target, scope, call))
                if call is not None:
                    return frozenset(found) | self.block(
                        [*call.args, *(k.value for k in call.keywords)], scope
                    )
        return frozenset(found) | self.block(ast.iter_child_nodes(node), scope)

    @staticmethod
    def followed(target: Any, scope: _Scope) -> bool:
        if isinstance(target, _FUNCTIONS):
            return True
        if isinstance(target, type):
            return target.__module__ == scope.module.get("__name__") and not issubclass(
                target, BaseException
            )
        if not callable(target):
            return False
        fn = inspect.unwrap(target)
        if not inspect.isfunction(fn):
            return False
        if fn.__module__ == scope.module.get("__name__"):
            return True
        return scope.home and fn.__module__.startswith("app.")

    @staticmethod
    def catcher(node: ast.Try | ast.TryStar, scope: _Scope) -> ast.ExceptHandler | None:
        """The first handler an ``HTTPException`` from the body would reach."""
        for handler in node.handlers:
            kinds = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
            for kind in kinds:
                cls = BaseException if kind is None else scope.static(kind)
                if isinstance(cls, type) and issubclass(HTTPException, cls):
                    return handler
                if isinstance(cls, type) and cls.__name__ == "HTTPException":
                    return handler  # FastAPI's subclass of Starlette's
        return None

    @staticmethod
    def reraises(handler: ast.ExceptHandler) -> bool:
        return any(isinstance(n, ast.Raise) and n.exc is None for n in _own_nodes(handler.body))

    # -- expressions -----------------------------------------------------

    def exception(self, expr: ast.expr, scope: _Scope) -> Found:
        """The statuses of the exception (or ``ActionRefusal``) ``expr`` is."""
        if isinstance(expr, ast.Call):
            if isinstance(expr.func, ast.Attribute) and expr.func.attr in {
                "http",
                "with_traceback",
            }:
                return self.exception(expr.func.value, scope)
            target = self.callee(expr.func, scope)
            if isinstance(target, type):
                return self.built(target, expr, scope)
            if isinstance(target, _FUNCTIONS) or (
                callable(target) and inspect.isfunction(inspect.unwrap(target))
            ):
                return self.returned(
                    self.enter(target, scope, expr), self.exception, self.unread(expr, scope)
                )
            return frozenset({self.unread(expr, scope)})
        value = scope.static(expr)
        if isinstance(value, HTTPException):
            return frozenset({value.status_code})
        if isinstance(value, ActionRefusal):
            return frozenset({value.http_status})
        if isinstance(value, type) and issubclass(value, BaseException):
            return (
                frozenset({self.unread(expr, scope)})
                if issubclass(value, HTTPException)
                else NOTHING
            )
        return self.through(expr, scope, self.exception)

    def built(self, cls: type, call: ast.Call, scope: _Scope) -> Found:
        name, position = "status_code", 0
        fields = getattr(cls, "__dataclass_fields__", {})
        if "http_status" in fields:  # ActionRefusal, external_payment.Refusal
            name, position = "http_status", list(fields).index("http_status")
            default = fields[name].default
            if (
                isinstance(default, int)
                and len(call.args) <= position
                and not any(isinstance(a, ast.Starred) for a in call.args)
                and all(k.arg not in (name, None) for k in call.keywords)
            ):
                return frozenset({int(default)})
        elif issubclass(cls, HTTPException):
            own = cls.__dict__.get("__init__")
            if own is not None and cls.__name__ != "HTTPException":
                inner = self.enter(own, scope, call)
                if inner is None:
                    return frozenset({self.unread(call, scope)})
                found: set[Status] = set()
                for n in _own_nodes(inner.node.body):
                    if (
                        isinstance(n, ast.Call)
                        and isinstance(n.func, ast.Attribute)
                        and n.func.attr == "__init__"
                    ):
                        found |= self.argument(n, name, position, inner)
                return frozenset(found) or frozenset({self.unread(call, scope)})
        elif issubclass(cls, BaseException):
            return NOTHING  # not an HTTP refusal; ``app.main`` may map it
        else:
            return frozenset({self.unread(call, scope)})
        return self.argument(call, name, position, scope)

    def argument(self, call: ast.Call, name: str, position: int, scope: _Scope) -> Found:
        for keyword in call.keywords:
            if keyword.arg == name:
                return self.status(keyword.value, scope)
        if len(call.args) > position and not any(
            isinstance(a, ast.Starred) for a in call.args[: position + 1]
        ):
            return self.status(call.args[position], scope)
        return frozenset({self.unread(call, scope)})

    def status(self, expr: ast.expr, scope: _Scope) -> Found:
        """The values an integer status expression can take."""
        if isinstance(expr, ast.Constant) and isinstance(expr.value, int):
            return frozenset({expr.value})
        value = scope.static(expr)
        if isinstance(value, int):
            return frozenset({int(value)})
        if isinstance(expr, ast.Attribute) and expr.attr in _STATUS_ATTRS:
            inner = self.exception(expr.value, scope)
            if inner and all(isinstance(s, int) for s in inner) and not self.caught(expr, scope):
                return inner
            return frozenset({self.unread(expr, scope)})
        if isinstance(expr, ast.Call):
            target = self.callee(expr.func, scope)
            if isinstance(target, _FUNCTIONS) or inspect.isfunction(target):
                return self.returned(
                    self.enter(target, scope, expr), self.status, self.unread(expr, scope)
                )
        return self.through(expr, scope, self.status)

    @staticmethod
    def caught(expr: ast.Attribute, scope: _Scope) -> bool:
        """``exc.status_code`` of a caught exception: whatever the body called
        may have raised it, services included, so no reading of it is complete."""
        if not isinstance(expr.value, ast.Name):
            return False
        home = scope.owner(expr.value.id)
        return home is not None and any(
            isinstance(v, tuple) and isinstance(v[0], ast.ExceptHandler)
            for v in home.locals.get(expr.value.id, [])
        )

    def through(self, expr: ast.expr, scope: _Scope, read: Callable[..., Found]) -> Found:
        """What both readings share: follow ``expr`` to the values it stands for."""
        if isinstance(expr, ast.Constant) and expr.value is None:
            return NOTHING
        if isinstance(expr, ast.Await):
            return read(expr.value, scope)
        if isinstance(expr, ast.NamedExpr):
            return read(expr.value, scope)
        if isinstance(expr, ast.IfExp):
            return read(expr.body, scope) | read(expr.orelse, scope)
        if isinstance(expr, ast.BoolOp):
            return frozenset().union(*(read(v, scope) for v in expr.values))
        if isinstance(expr, ast.Name):
            return self.name(expr, scope, read)
        found = self.looked_up(expr, None, scope, read)
        return found if found is not None else frozenset({self.unread(expr, scope)})

    def name(self, expr: ast.Name, scope: _Scope, read: Callable[..., Found]) -> Found:
        unread = frozenset({self.unread(expr, scope)})
        home = scope.owner(expr.id)
        if home is None:
            return unread
        key = ("name", read.__name__, home.node, expr.id, home.home)
        if key in self.active:
            self.particular += 1
            return NOTHING
        self.active.add(key)
        try:
            found: set[Status] = set()
            if expr.id in home.params:
                self.particular += 1
                if expr.id not in home.bound:
                    return unread
                value, where = home.bound[expr.id]
                found |= read(value, where)
            for value in home.locals.get(expr.id, []):
                if value is None:
                    return unread
                first, second = value
                if isinstance(first, ast.ExceptHandler):
                    if self.catcher(second, home) is first:
                        found |= self.block(second.body, home)
                elif second is None:
                    found |= read(first, home)
                else:
                    item = self.looked_up(first, second, home, read)
                    if item is None:
                        return unread
                    found |= item
            return frozenset(found)
        finally:
            self.active.discard(key)

    def looked_up(
        self, expr: ast.expr, index: int | None, scope: _Scope, read: Callable[..., Found]
    ) -> Found | None:
        """``TABLE[key]`` / ``TABLE.get(key, default)`` / a tuple, one item of it
        when ``index`` is given. ``None`` when it is none of those."""

        def item(node: ast.expr) -> Found | None:
            if index is None:
                return read(node, scope)
            if isinstance(node, ast.Tuple) and index < len(node.elts):
                return read(node.elts[index], scope)
            if isinstance(node, ast.IfExp):
                return join([node.body, node.orelse])
            if isinstance(node, (ast.Subscript, ast.Call, ast.Await)):
                return self.looked_up(node, index, scope, read)
            return None

        def join(nodes: Iterable[ast.expr]) -> Found | None:
            found: set[Status] = set()
            for node in nodes:
                one = item(node)
                if one is None:
                    return None
                found |= one
            return frozenset(found)

        table, extra = None, []
        if isinstance(expr, ast.Subscript):
            table = expr.value
        elif (
            isinstance(expr, ast.Call)
            and isinstance(expr.func, ast.Attribute)
            and expr.func.attr == "get"
        ):
            table, extra = expr.func.value, expr.args[1:]
        elif index is not None:
            call = expr.value if isinstance(expr, ast.Await) else expr
            if not isinstance(call, ast.Call):
                return item(expr)
            target = self.callee(call.func, scope)
            if not (isinstance(target, _FUNCTIONS) or inspect.isfunction(target)):
                return None

            def one(value: ast.expr, inner: _Scope) -> Found:
                found = self.looked_up(value, index, inner, read)
                return found if found is not None else frozenset({self.unread(value, inner)})

            one.__name__ = f"{read.__name__}[{index}]"
            return self.returned(self.enter(target, scope, call), one, self.unread(expr, scope))
        if table is None:
            return None
        if isinstance(table, ast.Dict):
            return join([*table.values, *extra])
        if isinstance(table, ast.Name) and (home := scope.owner(table.id)) is not None:
            values = home.locals.get(table.id, [])
            if len(values) == 1 and values[0] and isinstance(values[0][0], ast.Dict):
                return join([*values[0][0].values, *extra])
            return None
        constant = scope.static(table)
        if not isinstance(constant, dict):
            return None
        rows = [v if index is None else v[index] for v in constant.values()]
        if not all(isinstance(v, int) for v in rows):
            return None
        more = join(extra)
        return None if more is None else frozenset(int(v) for v in rows) | more

    @staticmethod
    def unread(expr: ast.AST, scope: _Scope) -> str:
        return f"{scope.label}: {re.sub(r'\s+', ' ', ast.unparse(expr))}"


def _dependencies(dependant: Any) -> Iterable[Callable[..., Any]]:
    for child in dependant.dependencies:
        if child.call is not None:
            yield child.call
        yield from _dependencies(child)


@cache
def statuses_of(fn: Callable[..., Any]) -> Found:
    """Every status ``fn`` can refuse with, and every one that cannot be read."""
    reader = _Reader()
    target = fn if inspect.isfunction(inspect.unwrap(fn)) else getattr(type(fn), "__call__", fn)
    return reader.raises(reader.enter(target))


def route_statuses(endpoint: Callable[..., Any], dependant: Any = None) -> Found:
    """``endpoint``'s statuses with those of the dependencies its module defines."""
    found = set(statuses_of(endpoint))
    home = inspect.unwrap(endpoint).__module__
    for call in _dependencies(dependant) if dependant is not None else ():
        if getattr(call, "__module__", type(call).__module__) == home:
            found |= statuses_of(call)
    return frozenset(found)
