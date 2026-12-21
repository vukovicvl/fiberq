# SPDX-License-Identifier: GPL-3.0-or-later
"""No function or method with a decorator is connected straight to a Qt signal.

A signal hands its slot all of its arguments: ``QAction.triggered`` hands it ``checked``. PyQt calls a slot
that takes fewer arguments again without the extra ones, but only when the call fails before the slot runs. A
decorator whose wrapper takes any arguments (a context manager used as a decorator, or a wrapper made with
``functools.wraps``) runs, hands them on, and the method raises TypeError inside it. ``delete_selected`` has
such a decorator from 1.8.0 (``link_sync.fiberq_retotals``), and FiberQ Toolbar > Selection > Delete selected,
connected straight to it, showed "FiberQPlugin.delete_selected() takes 1 positional argument but 2 were given"
on every click and deleted nothing. The tests that called ``delete_selected()`` themselves never saw it;
tests/test_link_sync.py now triggers the menu entry as a click triggers it.

The guard reads the source of fiberq/ and needs no QGIS. It fails for each ``<signal>.connect(<target>)``
whose target, by its name or through ``functools.partial``, is a function or method with a decorator other
than those in ``PASS_THROUGH``: connect it through a lambda that drops the signal's arguments, or through a
method without a decorator. The target is looked up as Python would find it where it can be told from the
source: ``self.<name>`` in the class the connection is made in and its base classes, ``core.<name>`` in the
plugin's class (each toolbar group in fiberq/ui/ is given the plugin as ``core``), and a bare name in the
functions around the connection and in its module. Any other target counts as every function and method of
that name in fiberq/, so a name that some class has with a decorator is reported.
"""
import ast
import pathlib

PACKAGE = pathlib.Path(__file__).resolve().parent.parent / "fiberq"

#: The class ``core`` is an instance of in fiberq/ui/ (``SelectionUI(self)`` and the other groups, in
#: main_plugin.py).
PLUGIN_CLASS = "FiberQPlugin"

#: Decorators that leave PyQt's handling of the extra arguments in place: ``staticmethod`` and ``classmethod``
#: put no Python wrapper around the call, and ``pyqtSlot`` tells PyQt which arguments the slot takes.
PASS_THROUGH = frozenset({"staticmethod", "classmethod", "pyqtSlot"})


def _decorator_name(node):
    """``fiberq_retotals`` for ``@fiberq_retotals()``, ``pyqtSlot`` for ``@QtCore.pyqtSlot(str)``."""
    if isinstance(node, ast.Call):
        node = node.func
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Name):
        return node.id
    return ast.unparse(node)


def _is_connect(node):
    """True for a call ``<something>.connect(<target>, ...)``."""
    if not isinstance(node, ast.Call) or not node.args:
        return False
    return isinstance(node.func, ast.Attribute) and node.func.attr == "connect"


def _wrapping(function):
    """The decorators of ``function`` that put a wrapper of their own around it."""
    return [name for name in map(_decorator_name, function.decorator_list) if name not in PASS_THROUGH]


class _Index:
    """Every class, method and function of the modules ``{path: source}``."""

    def __init__(self, sources):
        self.trees = {path: ast.parse(text, path) for path, text in sources.items()}
        self.classes = {}      # name -> [ClassDef]
        self.by_name = {}      # name -> [(owner, FunctionDef)]: every def of that name, at any depth
        self.parents = {}
        for path, tree in self.trees.items():
            for node in ast.walk(tree):
                for child in ast.iter_child_nodes(node):
                    self.parents[child] = node
                if isinstance(node, ast.ClassDef):
                    self.classes.setdefault(node.name, []).append(node)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    self.by_name.setdefault(node.name, []).append((path, node))

    def methods(self, class_name, name, seen=None):
        """The defs named ``name`` in the class ``class_name`` or, failing that, in its base classes."""
        seen = set() if seen is None else seen
        if class_name in seen:
            return []
        seen.add(class_name)
        found, bases = [], []
        for cls in self.classes.get(class_name, []):
            found += [item for item in cls.body
                      if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == name]
            bases += [_decorator_name(base) for base in cls.bases]
        if found:
            return found
        for base in bases:
            found += self.methods(base, name, seen)
        return found

    def enclosing(self, node, kinds):
        """The nodes of ``kinds`` around ``node``, the nearest first."""
        out = []
        node = self.parents.get(node)
        while node is not None:
            if isinstance(node, kinds):
                out.append(node)
            node = self.parents.get(node)
        return out

    def targets(self, path, call, target):
        """The defs ``target``, the first argument of ``call`` (a ``.connect``), can name."""
        if isinstance(target, ast.Call) and _decorator_name(target.func) == "partial" and target.args:
            return self.targets(path, call, target.args[0])
        if isinstance(target, ast.Attribute):
            owner = target.value
            classes = self.enclosing(call, ast.ClassDef)
            if isinstance(owner, ast.Name) and owner.id in ("self", "cls") and classes:
                found = self.methods(classes[0].name, target.attr)
            elif ast.unparse(owner) in ("core", "self.core"):
                found = self.methods(PLUGIN_CLASS, target.attr)
            else:
                found = []
            return found or [node for _path, node in self.by_name.get(target.attr, [])]
        if isinstance(target, ast.Name):
            for scope in self.enclosing(call, (ast.FunctionDef, ast.AsyncFunctionDef)) + [self.trees[path]]:
                found = [item for item in scope.body
                         if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == target.id]
                if found:
                    return found
            return [node for _path, node in self.by_name.get(target.id, [])]
        return []    # a lambda, or a call that makes the slot: nothing named

    def findings(self):
        """``(path, line, the connection, what wraps its target)`` for each target with a wrapping decorator."""
        out = []
        for path, tree in sorted(self.trees.items()):
            for call in ast.walk(tree):
                if not _is_connect(call):
                    continue
                for function in self.targets(path, call, call.args[0]):
                    wrapping = _wrapping(function)
                    if wrapping:
                        out.append((path, call.lineno, ast.unparse(call), "%s has @%s" % (
                            function.name, ", @".join(wrapping))))
                        break
        return out


def _package_sources():
    return {path.relative_to(PACKAGE.parent).as_posix(): path.read_text(encoding="utf-8")
            for path in sorted(PACKAGE.rglob("*.py"))}


def test_no_decorated_function_or_method_is_connected_straight_to_a_signal():
    """Every slot in fiberq/ that has a decorator is connected through a lambda or a method without one."""
    found = _Index(_package_sources()).findings()
    lines = "\n".join("%s:%d: %s -- %s" % item for item in found)
    assert found == [], "connected straight to a signal, which would hand it arguments it does not take:\n" + lines


#: Made-up modules for the guard's own check: each line that ends in "# reported" must be reported, and no other.
SAMPLE = {
    "fiberq/main_plugin.py": '''
import functools
from contextlib import contextmanager


@contextmanager
def retotals():
    yield


class FiberQPlugin:
    @retotals()
    def delete_selected(self):
        pass

    def save_all(self):
        pass

    @staticmethod
    def helper():
        pass

    @pyqtSlot()
    def loaded(self):
        pass

    def init(self, action, layer):
        action.triggered.connect(self.delete_selected)  # reported
        action.triggered.connect(functools.partial(self.delete_selected))  # reported
        action.triggered.connect(lambda _checked=False: self.delete_selected())
        action.triggered.connect(self.save_all)
        action.triggered.connect(self.helper)
        layer.styleLoaded.connect(self.loaded)
        action.triggered.connect(self.manager.save_all)  # reported
        action.triggered.connect(retotals)  # reported


class Child(FiberQPlugin):
    def init_child(self, action):
        action.triggered.connect(self.delete_selected)  # reported
''',
    "fiberq/ui/group.py": '''
def guarded(function):
    return function


class Group:
    def __init__(self, core):
        core.action.triggered.connect(core.delete_selected)  # reported
        core.action.triggered.connect(core.save_all)

        @guarded
        def local():
            pass
        core.action.triggered.connect(local)  # reported
''',
    "fiberq/core/manager.py": '''
class Manager:
    @guarded
    def save_all(self):
        pass

    def run(self, timer):
        timer.timeout.connect(self.save_all)  # reported
''',
}


def test_the_guard_reports_each_way_a_decorated_slot_is_connected_and_nothing_else():
    """The guard on ``SAMPLE``: a decorated method connected by its name or through ``functools.partial``, from
    its class, a subclass, the plugin's ``core`` and an unknown owner, and a decorated function, are reported;
    a lambda, a method without a decorator, a ``staticmethod`` and a ``pyqtSlot`` are not, nor is ``core.<name>``
    or ``self.<name>`` where only another class has a decorated method of that name. So the empty list above
    cannot come from a guard that sees nothing."""
    expected = sorted((path, number) for path, text in SAMPLE.items()
                      for number, line in enumerate(text.split("\n"), start=1) if line.endswith("# reported"))
    found = _Index(SAMPLE).findings()
    assert len(expected) == 8
    assert sorted((path, line) for path, line, _connection, _why in found) == expected, found
