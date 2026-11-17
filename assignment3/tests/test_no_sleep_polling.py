"""T-PRO-06, static half: no trigger of ours is a sleep-based polling loop.

T-PRO-06 asks for 0 sleep-loop polling constructs in our code: every proactive run is
started by the Hermes scheduler (a cron schedule) or by the run-now operator, never by a
loop that sleeps and looks again. This scan parses every Python file under
a3_assistant/, a3_memory/, src/, scripts/ and skills/ with ``ast`` and reports each call,
made once per iteration of a ``while`` loop (its condition included), a ``for`` loop or a
comprehension, at any depth of the loop body, of:

- ``sleep`` in any spelling: ``time.sleep``, ``asyncio.sleep``, a bare ``sleep``, an
  injected ``self._sleep`` or ``deps.sleep``, or a function bound to another name by an
  import (``from time import sleep as nap``), an assignment (``pause = time.sleep``) or a
  parameter default (``def run(nap=time.sleep)``);
- ``wait`` with a timeout: ``Event.wait(t)``, ``Condition.wait(t)``,
  ``Popen.wait(timeout=t)``, and ``wait_for`` with a timeout (``Condition.wait_for(p, t)``,
  ``asyncio.wait_for(stop.wait(), t)``). A wait without a timeout blocks until it is woken
  and is no poll;
- ``select`` with a timeout: ``select.select(r, w, x, t)``, ``selector.select(t)`` or
  ``selector.select(timeout=t)``;
- a function of the same file, or a method of the same class called on ``self`` or
  ``cls``, that makes one of these calls itself or through another such function: a loop
  that calls ``self._pause()``, which sleeps, is a sleep loop too.

The walk does not enter a function or a lambda defined inside a loop, because its body does
not run as part of the loop; a loop inside that function is judged on its own. Calls are
judged by the name they are written with, file by file, not by type. Not seen: a sleep
reached through a function of another module, an inherited method, ``functools.partial``
or ``getattr``; a blocking ``queue.get``, ``poll`` or socket ``accept`` with a timeout;
recursion. Reported although it is no poll: an unrelated function called ``wait`` with an
argument.

The proactive code (briefing, recap, watcher, proactive, calendar_intel, ledger, activity,
ledger_tools and the modules they share, the job registration and the run-now path of the
operator) must have no finding, and no exemption may name it. It also starts no timer and
loads no scheduler module, because a timer that arms itself again is a polling loop without
a loop statement. Every other finding is an infrastructure loop that triggers no proactive
run. Each is listed in ``EXEMPTIONS`` with its file, its function, the number of calls it
covers and the reason; an entry that does not match exactly that many findings fails the
test, so the table can neither go stale nor cover a new blocking call without a review. The
table is printed when the test runs. Standard library only; nothing of the scanned code is
imported.
"""

from __future__ import annotations

import ast
import functools
import textwrap
import unittest
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCANNED_DIRS = ("a3_assistant", "a3_memory", "src", "scripts", "skills")
CACHE_DIR = "__pycache__"
PROACTIVE_FILES = frozenset(
    {
        "a3_assistant/briefing.py",
        "a3_assistant/recap.py",
        "a3_assistant/watcher.py",
        "a3_assistant/proactive.py",
        "a3_assistant/calendar_intel.py",
        "a3_assistant/ledger.py",
        "a3_assistant/activity.py",
        "a3_assistant/ledger_tools.py",
        # The modules the proactive features share.
        "a3_assistant/mail_match.py",
        "a3_assistant/proactive_types.py",
        "src/a3_state/registration.py",
        # The run-now path of the operator (T-PRO-12): it asks Hermes to run a job now.
        "src/a3_operator/run_now.py",
    }
)
# Files of PROACTIVE_FILES that do not exist yet. Empty since the integration step of M6
# wrote a3_assistant/proactive.py, so the absence of any proactive file fails the test.
PENDING_PROACTIVE_FILES: frozenset[str] = frozenset()
MODULE_SCOPE = "<module>"

CALL_SLEEP = "sleep"
CALL_WAIT = "wait with a timeout"
CALL_SELECT = "select with a timeout"
# The names a blocking function is called by, after an alias is undone.
BLOCKING_NAMES = frozenset({"sleep", "wait", "wait_for", "select"})
# Calls that arm a timer, and the module of the standard event scheduler.
TIMER_CALLS = frozenset({"Timer", "call_later", "call_at", "setitimer"})
TIMER_MODULES = frozenset({"sched"})

FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef
# A function of one file: (its class, or "" for any other function; its name).
HelperKey = tuple[str, str]


@dataclass(frozen=True)
class Finding:
    """One blocking call that runs once per loop iteration."""

    path: str
    function: str
    line: int
    call: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line} in {self.function}: {self.call} inside a loop"


@dataclass(frozen=True)
class Exemption:
    """An infrastructure loop that triggers no proactive run, and why it waits.

    ``calls`` is the number of findings in that function; another number fails the test.
    """

    path: str
    function: str
    reason: str
    calls: int = 1

    def covers(self, finding: Finding) -> bool:
        return (finding.path, finding.function) == (self.path, self.function)


# Every loop below was read in its file. None of them starts a briefing, a recap, a watcher
# poll or any other proactive run; those are started by the Hermes scheduler only.
EXEMPTIONS: tuple[Exemption, ...] = (
    Exemption(
        "a3_assistant/guard.py",
        "_Writer.flush",
        "Bounded wait for the guard's log writer thread: checks every 5 ms until the queued "
        "lines are written or its timeout runs out (2 s by default, 1 s at interpreter "
        "exit); called at exit and by tests, never on a schedule.",
    ),
    Exemption(
        "src/a3_operator/__main__.py",
        "main",
        "Main thread of the run-now operator endpoint: waits for SIGTERM or SIGINT in 0.5 s "
        "steps, so that a signal handled on another thread is seen, then stops its server.",
    ),
    Exemption(
        "src/a3_router/__main__.py",
        "main",
        "Main thread of the routing proxy: waits for its stop event in 0.5 s steps, so that a "
        "SIGTERM delivered to another thread is noticed, then stops its server.",
    ),
    Exemption(
        "src/a3_router/state.py",
        "TurnFlusher.run",
        "Housekeeping thread of the routing proxy: closes abandoned turns in its own routing "
        "log at an interval of at most 5 s; it reads no calendar or mail and sends nothing.",
    ),
    Exemption(
        "src/a3_router/state.py",
        "HealthProber.run",
        "Health probe of the local model every A3_PROBE_INTERVAL_SECONDS (default 20 s), or "
        "A3_PROBE_RETRY_SECONDS after a failure that is not yet confirmed; it decides between "
        "local and cloud routing (ADR 0031).",
    ),
    Exemption(
        "src/a3_supervisor/children.py",
        "Child._watch",
        "Restart wait of one helper process of the start supervisor (M7, ADR 0070 point 2): "
        "after the helper exits it waits a backoff that doubles from "
        "A3_RESTART_FIRST_BACKOFF_SECONDS up to 60 s before it starts the helper again, and "
        "after the restart limit it waits until the oldest restart leaves the window; a stop "
        "wakes both waits at once. It restarts a process and starts no job.",
        calls=2,
    ),
    Exemption(
        "src/a3_supervisor/supervisor.py",
        "Supervisor._tailscale_up",
        "Bounded retry of `tailscale up` (M7): at most A3_TAILSCALE_UP_ATTEMPTS_PER_HOUR "
        "attempts (default 3), with a wait that grows from 5 s between them; a stop wakes the "
        "wait. It joins the tailnet and starts no job.",
    ),
    Exemption(
        "src/a3_supervisor/supervisor.py",
        "Supervisor.watch",
        "Watch loop of the start supervisor (M7): every A3_HEALTH_POLL_SECONDS (default 15 s) "
        "it reads the helpers' health, every A3_SECRET_REFRESH_SECONDS (default 300 s) the "
        "secrets and every A3_CONTROL_POLL_SECONDS (default 60 s) the restart switch; a stop "
        "wakes the wait. It may restart a helper or the container (ADR 0018), and it starts no "
        "proactive run: those come from the Hermes scheduler only.",
    ),
    Exemption(
        "src/a3_state/bucket.py",
        "GcsBucket._send",
        "Bounded retry of one Cloud Storage request: a backoff (0.2 s, doubling) before each "
        "retry, at most ``attempts`` tries (3 by default), then it returns.",
    ),
    Exemption(
        "src/a3_state/bucket.py",
        "GcsBucket.list",
        "Pages through one Cloud Storage listing, one request per page; the only wait is the "
        "bounded retry backoff inside GcsBucket._send. It lists objects of the state bucket "
        "and starts no job.",
    ),
    Exemption(
        "src/a3_state/restore.py",
        "_Budget.call",
        "Bounded retry of one Cloud Storage call of the restore at boot, before the gateway "
        "starts: pauses of 1 s doubling up to 8 s within A3_STATE_RESTORE_WAIT_SECONDS "
        "(default 60 s) in all, then it gives up.",
    ),
    Exemption(
        "src/a3_state/service.py",
        "MarkerService._serve",
        "Accept loop of the marker service: its listening socket times out every 0.1 s so that "
        "a stop is seen, and after a transient accept failure (for example too many open "
        "files) it pauses 0.1 s before it accepts again; it answers marker requests only.",
    ),
    Exemption(
        "src/a3_state/sync.py",
        "SyncDaemon._work",
        "File-change poll of the state sync daemon: every A3_STATE_POLL_SECONDS (default 2 s) "
        "it compares the Hermes home with the last snapshot and backs it up; a stop or a "
        "snapshot request wakes the wait at once (an injected sleep for tests, or the wake "
        "event, in two places).",
        calls=3,
    ),
    Exemption(
        "src/a3_state/sync.py",
        "SyncDaemon.run",
        "Main thread of the state sync daemon: waits for its stop event in 0.5 s steps, then "
        "runs the shutdown with the final snapshot.",
    ),
    Exemption(
        "scripts/m4_live_gate.py",
        "GuardLogReader.settled_calls",
        "Developer tool of the M4 live gate (laptop only, never deployed): waits up to 2 s in "
        "0.2 s steps for a guard result line that is still being written.",
    ),
    Exemption(
        "scripts/m4_live_gate.py",
        "ModelProxy.wait_idle",
        "Developer tool of the M4 live gate: waits up to its limit in 0.1 s steps until no "
        "model request is in flight.",
    ),
    Exemption(
        "scripts/m4_live_gate.py",
        "ProcessGroup.stop_one",
        "Developer tool of the M4 live gate: cleanup, up to three waits of 5 s for a killed "
        "process to exit.",
    ),
    Exemption(
        "scripts/m4_live_gate.py",
        "ProcessGroup.stop_all",
        "Developer tool of the M4 live gate: cleanup at the end of a run, stops the processes "
        "it started one after another, newest first, each with the bounded waits of stop_one.",
    ),
    Exemption(
        "scripts/m4_live_gate.py",
        "wait_for_health",
        "Developer tool of the M4 live gate: waits up to --start-timeout in 0.5 s steps for "
        "the gateway it started to answer /health.",
    ),
    Exemption(
        "scripts/m4_live_gate.py",
        "start_fake_broker",
        "Developer tool of the M4 live gate: waits up to 30 s in 0.2 s steps for its fake "
        "broker child to write the port file and listen (one pause in each of two places).",
        calls=2,
    ),
    Exemption(
        "scripts/m6_cron_check.py",
        "wait_until",
        "Developer tool of the M6 cron check (laptop only, never deployed): its only waiting "
        "loop, in steps of at most 0.5 s up to a fixed deadline, for its broker child, the "
        "gateway's /health, the operator port and the cron runs that the Hermes scheduler "
        "starts, which it follows in cron/executions.db; the loop starts no proactive run.",
    ),
    Exemption(
        "scripts/m4_live_google.py",
        "start_broker",
        "Developer tool of the M4 live Google run (laptop only, never deployed): waits up to "
        "15 s in 0.05 s steps for the broker it started to log that it listens.",
    ),
    Exemption(
        "scripts/m4_live_google.py",
        "find_draft_message",
        "Developer tool of the M4 live Google run: at most four listings of the drafts, 2 s "
        "apart, to find the draft the run created.",
    ),
    Exemption(
        "scripts/m4_live_google.py",
        "wait_until",
        "Developer tool of the M4 live Google run: the timed wait of a live clause, in steps "
        "of at most 5 s up to a fixed deadline, with a progress line.",
    ),
    Exemption(
        "scripts/m4_live_google.py",
        "watch_reauth",
        "Developer tool of the M4 live Google run (T-REL-08): looks at the token file once a "
        "second and probes the broker every 10 s, for at most 30 minutes, while the owner "
        "authorizes again, to time the token pickup.",
    ),
    Exemption(
        "scripts/m4_live_google.py",
        "_idle_run",
        "Developer tool of the M4 live Google run: the idle measurement takes a fixed number "
        "of samples of the Hermes home spread over the idle period, waiting for each sample "
        "time with wait_until; it sends nothing to the agent.",
    ),
    Exemption(
        "scripts/m4_live_google.py",
        "_stop_group",
        "Developer tool of the M4 live Google run: cleanup, one timed wait after SIGTERM "
        "(30 s) and one after SIGKILL (10 s) for the process group it started.",
    ),
    Exemption(
        "scripts/m4_live_google.py",
        "start_hermes",
        "Developer tool of the M4 live Google run: waits up to 180 s in 1 s steps for the "
        "Hermes gateway it started to answer /health.",
    ),
    Exemption(
        "scripts/m9_performance.py",
        "run_prompts",
        "Developer tool of the M9 performance run (laptop only, never deployed): one fixed "
        "pause of --pause seconds (default 5 s) before each timed chat request after the "
        "first, so that the requests reach the agent one at a time and apart; it polls "
        "nothing, waits for no condition and starts no proactive run.",
    ),
)


def callee_name(func: ast.expr, aliases: Mapping[str, str]) -> str:
    """The called name as written, with an alias undone and leading underscores dropped, so
    that ``time.sleep``, ``self._sleep`` and ``nap`` (``from time import sleep as nap``) are
    all ``sleep``. Empty when the callee is not a name or an attribute."""
    if isinstance(func, ast.Name):
        name = aliases.get(func.id, func.id)
    elif isinstance(func, ast.Attribute):
        name = aliases.get(func.attr, func.attr)
    else:
        return ""
    return name.lstrip("_")


def _is_none(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value is None


def has_timeout(call: ast.Call, position: int) -> bool:
    """True when the call passes a timeout that is not ``None``: as the ``timeout`` keyword
    or as the positional argument at ``position``."""
    for keyword in call.keywords:
        if keyword.arg == "timeout":
            return not _is_none(keyword.value)
    return len(call.args) > position and not _is_none(call.args[position])


def blocking_call(call: ast.Call, aliases: Mapping[str, str]) -> str:
    """The kind of blocking call ``call`` is (``CALL_*``), or empty when it is none."""
    name = callee_name(call.func, aliases)
    if name == "sleep":
        return CALL_SLEEP
    if name == "wait" and has_timeout(call, 0):
        return CALL_WAIT
    if name == "wait_for" and has_timeout(call, 1):
        return CALL_WAIT
    # select.select(r, w, x, timeout), or the select(timeout) of a selector: one argument.
    if name == "select" and has_timeout(call, 0 if len(call.args) == 1 else 3):
        return CALL_SELECT
    return ""


def _blocking_name(value: ast.expr, aliases: Mapping[str, str]) -> str:
    """The blocking function an expression stands for (one of ``BLOCKING_NAMES``), or empty.
    A conditional (``sleep or time.sleep``, ``a if b else time.sleep``) stands for one too."""
    if isinstance(value, ast.Name | ast.Attribute):
        name = callee_name(value, aliases)
        return name if name in BLOCKING_NAMES else ""
    if isinstance(value, ast.IfExp):
        return _blocking_name(value.body, aliases) or _blocking_name(value.orelse, aliases)
    if isinstance(value, ast.BoolOp):
        for item in value.values:
            name = _blocking_name(item, aliases)
            if name:
                return name
    return ""


def _bound_name(target: ast.expr) -> str:
    if isinstance(target, ast.Name):
        return target.id
    if isinstance(target, ast.Attribute):
        return target.attr
    return ""


def _defaults(arguments: ast.arguments) -> list[tuple[str, ast.expr]]:
    """Each parameter that has a default, with that default."""
    positional = [*arguments.posonlyargs, *arguments.args]
    with_default = positional[len(positional) - len(arguments.defaults) :]
    pairs = [
        (arg.arg, default) for arg, default in zip(with_default, arguments.defaults, strict=True)
    ]
    for arg, keyword_default in zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True):
        if keyword_default is not None:
            pairs.append((arg.arg, keyword_default))
    return pairs


def name_aliases(tree: ast.Module) -> dict[str, str]:
    """Names that stand for another name in this file: alias -> the name it stands for.

    An import under another name (``from select import select as pick``) binds any name. An
    assignment (``pause = time.sleep``, ``self._pause = time.sleep``) or a parameter default
    (``def run(nap=time.sleep)``) binds a name to a blocking function (``BLOCKING_NAMES``).
    """
    aliases = {
        alias.asname: alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
        if alias.asname
    }
    bound: dict[str, str] = {}
    for node in ast.walk(tree):
        pairs: list[tuple[str, ast.expr]] = []
        if isinstance(node, ast.Assign):
            pairs = [(_bound_name(target), node.value) for target in node.targets]
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            pairs = [(_bound_name(node.target), node.value)]
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            pairs = _defaults(node.args)
        for name, value in pairs:
            blocking = _blocking_name(value, aliases)
            if name and blocking and name != blocking:
                bound[name] = blocking
    return {**aliases, **bound}


def _own_nodes(function: FunctionNode) -> Iterator[ast.AST]:
    """The nodes of a function body in source order, without the functions, lambdas and
    classes defined in it."""
    pending: list[ast.AST] = list(reversed(function.body))
    while pending:
        node = pending.pop()
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda | ast.ClassDef):
            continue
        yield node
        pending.extend(reversed(list(ast.iter_child_nodes(node))))


def _functions(tree: ast.Module) -> list[tuple[HelperKey, FunctionNode, str]]:
    """Every function of the file: its key, its node and the class ``self`` stands for in it.
    A method is keyed by its class and its name, any other function by its name alone."""
    found: list[tuple[HelperKey, FunctionNode, str]] = []

    def visit(node: ast.AST, owner: str, in_class_body: bool) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                visit(child, child.name, True)
            elif isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
                found.append(((owner if in_class_body else "", child.name), child, owner))
                visit(child, owner, False)
            else:
                visit(child, owner, in_class_body)

    visit(tree, "", False)
    return found


def helper_key(func: ast.expr, owner: str) -> HelperKey | None:
    """The function of the same file a call names: a bare name, or a method of ``owner``
    called on ``self`` or ``cls``. None for any other callee."""
    if isinstance(func, ast.Name):
        return ("", func.id)
    if (
        owner
        and isinstance(func, ast.Attribute)
        and isinstance(func.value, ast.Name)
        and func.value.id in ("self", "cls")
    ):
        return (owner, func.attr)
    return None


def blocking_helpers(tree: ast.Module, aliases: Mapping[str, str]) -> dict[HelperKey, str]:
    """The functions of the file that block, with the kind of the blocking call (``CALL_*``).

    A function blocks when its own body makes a blocking call, or calls a function of the
    file that blocks; the second rule is applied until nothing changes."""
    functions = _functions(tree)
    helpers: dict[HelperKey, str] = {}
    for key, node, _owner in functions:
        for inner in _own_nodes(node):
            kind = blocking_call(inner, aliases) if isinstance(inner, ast.Call) else ""
            if kind and key not in helpers:
                helpers[key] = kind
    changed = True
    while changed:
        changed = False
        for key, node, owner in functions:
            if key in helpers:
                continue
            for inner in _own_nodes(node):
                target = helper_key(inner.func, owner) if isinstance(inner, ast.Call) else None
                if target is not None and target in helpers:
                    helpers[key] = helpers[target]
                    changed = True
                    break
    return helpers


class LoopScanner(ast.NodeVisitor):
    """Collects every blocking call that runs once per iteration of a loop."""

    def __init__(
        self,
        path: str,
        aliases: Mapping[str, str],
        helpers: Mapping[HelperKey, str] | None = None,
    ) -> None:
        self.path = path
        self.findings: list[Finding] = []
        self._aliases = aliases
        self._helpers: Mapping[HelperKey, str] = helpers if helpers is not None else {}
        self._scope: list[str] = []
        self._classes: list[str] = []
        self._in_loop = False

    def _visit_all(self, nodes: Iterable[ast.AST], *, in_loop: bool) -> None:
        saved, self._in_loop = self._in_loop, in_loop
        for node in nodes:
            self.visit(node)
        self._in_loop = saved

    def _enter(self, node: ast.AST, name: str, *, in_loop: bool) -> None:
        self._scope.append(name)
        self._visit_all(ast.iter_child_nodes(node), in_loop=in_loop)
        self._scope.pop()

    # A function or a lambda defined in a loop does not run as part of that loop.

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._enter(node, node.name, in_loop=False)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._enter(node, node.name, in_loop=False)

    def visit_Lambda(self, node: ast.Lambda) -> None:
        self._visit_all(ast.iter_child_nodes(node), in_loop=False)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        # A class body runs where it is written; its methods are functions.
        self._classes.append(node.name)
        self._enter(node, node.name, in_loop=self._in_loop)
        self._classes.pop()

    # What a loop runs once per iteration: the condition of a while loop, the target and
    # the body of a for loop. The iterable of a for loop and the else block run once.

    def visit_While(self, node: ast.While) -> None:
        self._visit_all([node.test, *node.body], in_loop=True)
        self._visit_all(node.orelse, in_loop=self._in_loop)

    def visit_For(self, node: ast.For) -> None:
        self._for(node)

    def visit_AsyncFor(self, node: ast.AsyncFor) -> None:
        self._for(node)

    def _for(self, node: ast.For | ast.AsyncFor) -> None:
        self._visit_all([node.iter], in_loop=self._in_loop)
        self._visit_all([node.target, *node.body], in_loop=True)
        self._visit_all(node.orelse, in_loop=self._in_loop)

    # A comprehension evaluates its first iterable once and everything else per item.

    def visit_ListComp(self, node: ast.ListComp) -> None:
        self._comprehension(node.generators, [node.elt])

    def visit_SetComp(self, node: ast.SetComp) -> None:
        self._comprehension(node.generators, [node.elt])

    def visit_GeneratorExp(self, node: ast.GeneratorExp) -> None:
        self._comprehension(node.generators, [node.elt])

    def visit_DictComp(self, node: ast.DictComp) -> None:
        self._comprehension(node.generators, [node.key, node.value])

    def _comprehension(self, generators: list[ast.comprehension], results: list[ast.expr]) -> None:
        first, *rest = generators
        self._visit_all([first.iter], in_loop=self._in_loop)
        repeated: list[ast.AST] = [first.target, *first.ifs]
        for generator in rest:
            repeated += [generator.target, generator.iter, *generator.ifs]
        self._visit_all([*repeated, *results], in_loop=True)

    def visit_Call(self, node: ast.Call) -> None:
        if self._in_loop:
            call = blocking_call(node, self._aliases)
            if not call:
                owner = self._classes[-1] if self._classes else ""
                target = helper_key(node.func, owner)
                if target is not None and target in self._helpers:
                    call = f"{self._helpers[target]} through {target[1]}()"
            if call:
                function = ".".join(self._scope) or MODULE_SCOPE
                self.findings.append(Finding(self.path, function, node.lineno, call))
        self.generic_visit(node)


def scan_source(path: str, source: str) -> list[Finding]:
    """The findings of one file, by line."""
    tree = ast.parse(source, path)
    aliases = name_aliases(tree)
    scanner = LoopScanner(path, aliases, blocking_helpers(tree, aliases))
    scanner.visit(tree)
    return sorted(scanner.findings, key=lambda finding: finding.line)


def timer_starts(path: str, source: str) -> list[str]:
    """Each place of one file that arms a timer or loads the scheduler module, by line."""
    tree = ast.parse(source, path)
    aliases = name_aliases(tree)
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = callee_name(node.func, aliases)
            if name in TIMER_CALLS:
                found.append((node.lineno, f"{name} call"))
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] in TIMER_MODULES:
                    found.append((node.lineno, f"import of {alias.name}"))
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.module.split(".")[0] in TIMER_MODULES:
                found.append((node.lineno, f"import from {node.module}"))
    return [f"{path}:{line}: {what}" for line, what in sorted(found)]


def python_files() -> list[str]:
    """Every Python file under the scanned directories, relative and in a stable order."""
    found: list[str] = []
    for folder in SCANNED_DIRS:
        for path in (ROOT / folder).rglob("*.py"):
            parts = path.relative_to(ROOT).parts
            if not any(part == CACHE_DIR or part.startswith(".") for part in parts):
                found.append(path.relative_to(ROOT).as_posix())
    return sorted(found)


def _source(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


@functools.cache
def scan_tree() -> tuple[Finding, ...]:
    """The findings of every scanned file."""
    return tuple(
        finding
        for relative in python_files()
        for finding in scan_source(relative, _source(relative))
    )


def covered(exemption: Exemption, findings: Iterable[Finding]) -> list[Finding]:
    return [finding for finding in findings if exemption.covers(finding)]


def exemption_table(findings: Iterable[Finding]) -> list[str]:
    """One printable row per exemption, with the lines it covers today."""
    found = tuple(findings)
    rows = []
    for exemption in EXEMPTIONS:
        lines = ", ".join(str(item.line) for item in covered(exemption, found))
        rows.append(
            f"{exemption.path} | {exemption.function} | {exemption.calls} call(s), lines "
            f"{lines or 'none'} | {exemption.reason}"
        )
    return rows


class SleepLoopScanTests(unittest.TestCase):
    """T-PRO-06: 0 sleep-loop polling constructs; the exempt loops are named and explained."""

    def test_every_scanned_directory_is_read(self) -> None:
        files = python_files()
        for folder in SCANNED_DIRS:
            self.assertTrue((ROOT / folder).is_dir(), folder)
            self.assertTrue(any(name.startswith(f"{folder}/") for name in files), folder)
        self.assertIn("src/a3_state/registration.py", files)

    def test_every_proactive_file_is_scanned(self) -> None:
        # A missing or renamed file would pass the checks below without being read.
        missing = sorted(PROACTIVE_FILES - PENDING_PROACTIVE_FILES - set(python_files()))
        self.assertEqual(missing, [])
        self.assertLessEqual(PENDING_PROACTIVE_FILES, PROACTIVE_FILES)

    def test_no_sleep_loop_outside_the_exemption_table(self) -> None:
        unexplained = [
            str(finding)
            for finding in scan_tree()
            if not any(exemption.covers(finding) for exemption in EXEMPTIONS)
        ]
        self.assertEqual(unexplained, [])

    def test_the_proactive_code_has_no_finding_and_no_exemption(self) -> None:
        self.assertEqual([str(item) for item in scan_tree() if item.path in PROACTIVE_FILES], [])
        self.assertEqual([item.path for item in EXEMPTIONS if item.path in PROACTIVE_FILES], [])

    def test_the_proactive_code_arms_no_timer(self) -> None:
        present = sorted(PROACTIVE_FILES & set(python_files()))
        armed = [line for relative in present for line in timer_starts(relative, _source(relative))]
        self.assertEqual(armed, [])

    def test_every_exemption_still_matches_a_finding(self) -> None:
        print("\nT-PRO-06 exemptions: file | function | calls, lines | reason")
        for row in exemption_table(scan_tree()):
            print(f"- {row}")
        mismatched = [
            f"{exemption.path} | {exemption.function}: {exemption.calls} expected, "
            f"{len(covered(exemption, scan_tree()))} found"
            for exemption in EXEMPTIONS
            if len(covered(exemption, scan_tree())) != exemption.calls
        ]
        self.assertEqual(mismatched, [])

    def test_exemptions_are_unique_and_explained(self) -> None:
        keys = [(exemption.path, exemption.function) for exemption in EXEMPTIONS]
        self.assertEqual(len(keys), len(set(keys)))
        for exemption in EXEMPTIONS:
            with self.subTest(path=exemption.path, function=exemption.function):
                self.assertTrue((ROOT / exemption.path).is_file())
                self.assertGreaterEqual(exemption.calls, 1)
                self.assertGreaterEqual(len(exemption.reason), 40)
                self.assertTrue(exemption.reason.isascii())


class DetectorTests(unittest.TestCase):
    """The scanner on small synthetic sources: test inputs, not code of the project."""

    def calls(self, source: str) -> list[tuple[str, int, str]]:
        found = scan_source("sample.py", textwrap.dedent(source))
        return [(item.function, item.line, item.call) for item in found]

    def test_each_kind_of_blocking_call_in_a_loop_is_found(self) -> None:
        cases = {
            "while True:\n    time.sleep(1)\n": CALL_SLEEP,
            "for item in items:\n    sleep(0.5)\n": CALL_SLEEP,
            "while True:\n    self._sleep(2)\n": CALL_SLEEP,
            "while True:\n    deps.sleep(2)\n": CALL_SLEEP,
            "while not stop.wait(5):\n    pass\n": CALL_WAIT,
            "while True:\n    event.wait(timeout=2)\n": CALL_WAIT,
            "for process in group:\n    process.wait(timeout=10)\n": CALL_WAIT,
            "while True:\n    ready.wait_for(lambda: done, 2)\n": CALL_WAIT,
            "while True:\n    asyncio.wait_for(stop.wait(), timeout=5)\n": CALL_WAIT,
            "while True:\n    select.select(r, [], [], 1.0)\n": CALL_SELECT,
            "while True:\n    selector.select(timeout=0.5)\n": CALL_SELECT,
            "while True:\n    selector.select(0.5)\n": CALL_SELECT,
            "values = [time.sleep(1) for _ in range(3)]\n": CALL_SLEEP,
            "values = {key: sleep(1) for key in keys}\n": CALL_SLEEP,
            "values = list(x for x in xs if not stop.wait(1))\n": CALL_WAIT,
        }
        for source, call in cases.items():
            with self.subTest(source=source):
                self.assertEqual([found[2] for found in self.calls(source)], [call])

    def test_an_async_loop_is_a_loop(self) -> None:
        source = """
            async def run(stream):
                async for item in stream:
                    await asyncio.sleep(1)
                while True:
                    await asyncio.sleep(1)
        """
        self.assertEqual(self.calls(source), [("run", 4, CALL_SLEEP), ("run", 6, CALL_SLEEP)])

    def test_an_imported_alias_is_resolved(self) -> None:
        source = """
            from time import sleep as nap
            from select import select as pick
            while True:
                nap(1)
                pick(r, w, x, 2)
        """
        self.assertEqual(
            self.calls(source), [(MODULE_SCOPE, 5, CALL_SLEEP), (MODULE_SCOPE, 6, CALL_SELECT)]
        )

    def test_a_blocking_function_kept_under_another_name_is_resolved(self) -> None:
        source = """
            pause = time.sleep
            hold = None or stop.wait

            class Poller:
                def __init__(self, nap=None):
                    self._nap = nap if nap is not None else time.sleep

                def run(self, *, rest=time.sleep):
                    while True:
                        pause(1)
                        hold(5)
                        self._nap(2)
                        rest(3)
        """
        self.assertEqual(
            self.calls(source),
            [
                ("Poller.run", 11, CALL_SLEEP),
                ("Poller.run", 12, CALL_WAIT),
                ("Poller.run", 13, CALL_SLEEP),
                ("Poller.run", 14, CALL_SLEEP),
            ],
        )

    def test_a_call_at_any_depth_of_the_loop_body_is_found(self) -> None:
        source = """
            class Poller:
                def run(self):
                    while self.running:
                        try:
                            with self.lock:
                                if self.ready():
                                    self.handle()
                                else:
                                    time.sleep(self.interval)
                        finally:
                            self.count += 1
        """
        self.assertEqual(self.calls(source), [("Poller.run", 10, CALL_SLEEP)])

    def test_a_loop_that_calls_a_function_of_the_file_that_blocks_is_found(self) -> None:
        source = """
            def pause():
                time.sleep(5)

            def rest():
                pause()

            def run():
                def nap():
                    stop.wait(1)
                while True:
                    check()
                    pause()
                    rest()
                    nap()
        """
        self.assertEqual(
            self.calls(source),
            [
                ("run", 13, f"{CALL_SLEEP} through pause()"),
                ("run", 14, f"{CALL_SLEEP} through rest()"),
                ("run", 15, f"{CALL_WAIT} through nap()"),
            ],
        )

    def test_a_loop_that_calls_a_method_of_its_class_that_blocks_is_found(self) -> None:
        source = """
            class Poller:
                def _pause(self):
                    self._stop.wait(5)

                def run(self):
                    while True:
                        self.check()
                        self._pause()
                        other._pause()
        """
        self.assertEqual(self.calls(source), [("Poller.run", 9, f"{CALL_WAIT} through _pause()")])

    def test_a_function_that_does_not_block_is_no_helper(self) -> None:
        source = """
            class Poller:
                def _pause(self):
                    self._stop.wait()

                def run(self):
                    while True:
                        self._pause()
                        later()

            class Other:
                def run(self):
                    while True:
                        self._pause()

            def later():
                def inner():
                    time.sleep(1)
                return inner

            def once():
                pause_once()

            def pause_once():
                time.sleep(1)
        """
        self.assertEqual(self.calls(source), [])

    def test_nested_loops_report_a_call_once(self) -> None:
        source = """
            while True:
                for item in items:
                    time.sleep(1)
        """
        self.assertEqual(self.calls(source), [(MODULE_SCOPE, 4, CALL_SLEEP)])

    def test_a_loop_in_a_function_defined_in_a_loop_is_judged_on_its_own(self) -> None:
        source = """
            while True:
                def worker():
                    while True:
                        time.sleep(1)
        """
        self.assertEqual(self.calls(source), [("worker", 5, CALL_SLEEP)])

    def test_what_is_not_a_poll_is_not_found(self) -> None:
        cases = (
            "time.sleep(1)\n",
            "def pause():\n    time.sleep(1)\n",
            "while True:\n    stop.wait()\n",
            "while True:\n    stop.wait(None)\n",
            "while True:\n    process.wait(timeout=None)\n",
            "while True:\n    ready.wait_for(lambda: done)\n",
            "while True:\n    self._wait_for(changed)\n",
            "while True:\n    asyncio.wait_for(task, None)\n",
            "while True:\n    select.select(r, w, x)\n",
            "while True:\n    selector.select()\n",
            "while True:\n    selector.select(None)\n",
            "while True:\n    def later():\n        time.sleep(1)\n    run(later)\n",
            "while True:\n    handlers.append(lambda: time.sleep(1))\n",
            "for item in items:\n    pass\nelse:\n    time.sleep(1)\n",
            "while busy():\n    pass\nelse:\n    time.sleep(1)\n",
            "for item in range(int(time.sleep(0) or 3)):\n    pass\n",
            "values = [item for item in sleep(1)]\n",
            "while True:\n    sleeper.snooze(1)\n",
            "interval = config.wait_seconds\nwhile True:\n    interval(1)\n",
        )
        for source in cases:
            with self.subTest(source=source):
                self.assertEqual(self.calls(source), [])

    def test_a_timer_or_a_scheduler_is_found_anywhere(self) -> None:
        source = """
            import sched
            import threading
            from sched import scheduler

            def tick():
                threading.Timer(300, tick).start()
                loop.call_later(300, tick)
                signal.setitimer(signal.ITIMER_REAL, 300, 300)
        """
        self.assertEqual(
            timer_starts("sample.py", textwrap.dedent(source)),
            [
                "sample.py:2: import of sched",
                "sample.py:4: import from sched",
                "sample.py:7: Timer call",
                "sample.py:8: call_later call",
                "sample.py:9: setitimer call",
            ],
        )
        quiet = "import threading\nlock = threading.Lock()\nthreading.Thread(target=run)\n"
        self.assertEqual(timer_starts("sample.py", quiet), [])

    def test_an_exemption_covers_one_function_of_one_file(self) -> None:
        exemption = Exemption("src/x.py", "Daemon.run", "a reason long enough to explain it")
        self.assertEqual(exemption.calls, 1)
        self.assertTrue(exemption.covers(Finding("src/x.py", "Daemon.run", 9, CALL_SLEEP)))
        self.assertFalse(exemption.covers(Finding("src/x.py", "Daemon.stop", 9, CALL_SLEEP)))
        self.assertFalse(exemption.covers(Finding("src/y.py", "Daemon.run", 9, CALL_SLEEP)))

    def test_an_exemption_counts_the_calls_it_covers(self) -> None:
        # A second blocking call in an exempt function is a new finding to review.
        source = """
            class Daemon:
                def run(self):
                    while True:
                        time.sleep(1)
                        self._stop.wait(2)
        """
        found = scan_source("src/x.py", textwrap.dedent(source))
        exemption = Exemption("src/x.py", "Daemon.run", "a reason long enough to explain it")
        self.assertEqual(len(covered(exemption, found)), 2)
        self.assertNotEqual(len(covered(exemption, found)), exemption.calls)


if __name__ == "__main__":
    unittest.main()
