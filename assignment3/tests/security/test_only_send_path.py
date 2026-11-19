"""Offline evidence for the M4 clause of T-SEC-18: "the only send path is the gated tool".

``tests/test_plugin_no_send_tools.py`` holds the plugin's tool list. This file holds the
rest of the repository: every tracked text file of the assignment directory is read
(parsed, not run), the real broker is driven over a fake Google, and the real plugin is
driven over the real broker.

Which files are read. Every file Git tracks under the assignment directory, plus files in
the source directories that are not tracked yet, except the planning package, ``.artifacts``,
``.venv`` and lock files (``git ls-files``, read-only). A copy of the assignment without
Git is walked instead; the walk never opens a hidden file other than seven named templates,
so a local ``.env`` or token file is not read. Files under ``tests/`` are not shipped code
and hold the fakes: they are held to the two rules that would show a real send from a test
(no mail library is imported, no mail provider is named), not to the others. The tools
under ``scripts/`` that a person runs by hand (``DEVELOPER_TOOLS``) are read like shipped
code, with the differences listed per tool in ``TOOL_EXEMPTIONS``, ``TOOL_IMPORTS`` and
``TOOL_HOSTS``, each with its reason. "Service code" is the shipped Python code without
those tools: the plugin packages ``a3_assistant`` and ``a3_memory`` at the assignment root
and the packages under ``src`` (``a3_broker``, ``a3_router``, ``a3_operator`` and the state
sync ``a3_state``). ``a3_state`` and ``a3_memory`` came with M5 and are held to the same
tables: ``a3_state`` writes two hosts, the Cloud Storage endpoint and the metadata server
that issues its token, in one file; it names no Gmail address, imports no mail library
(one file takes the header type ``email.message.Message`` for an annotation) and holds no
broker call. ``a3_memory`` imports no module that opens a connection. M7 added two
packages, held to the same tables: the start supervisor ``a3_supervisor``, the one service
package that starts programs (``SERVICE_PROGRAM_STARTERS``: one file, which starts the
helper processes of the instance from fixed command lists and names no mail program), and
the web UI ``a3_web``, which listens on the container port and forwards to loopback only.

What is asserted, in this order:

1. Repository scan. The Gmail send endpoint is written in one file, the broker's Google
   module. Every Gmail address is built from one constant, and the only request built
   from it that is neither a read nor a draft is the send address, which one function
   uses. No mail delivery library, no third-party package and no mail program is
   imported, started or named. No file names a mail protocol, the mail sender of the
   Hermes command line, a mail deliver target or a well-known mail delivery provider.
   Three allow lists hold what service code may do towards the network: every module it
   imports or reaches is a listed harmless one or is listed for that file with a reason
   (``CAPABLE_MODULES``: the files that hold a module that can open a connection or load
   code by name); every host it writes, after a scheme or as a text that is a host name
   as a whole, is in ``KNOWN_HOSTS``; and every place that hands a request to the HTTP
   transport of the tools is in ``REQUEST_SITES`` with its method. A module counts as
   reached in the forms the module reader follows (``ModuleReader``; the list is under
   "What the module reader follows" below). A use of a module in one of the forms the
   reader knows it cannot follow (also listed there) is an offence.
   The attributes are held by an allow list as well, because a deny list of capable
   attributes cannot be complete (``uuid._get_command_stdout`` starts any program and was
   in none): every attribute that service code takes by a fixed name from a module that
   is not first-party, in one of the forms the reader follows, is in ``LIBRARY_USES``,
   which is held to exactly what is used, so a new attribute fails until it is looked at;
   a name of a library module that starts with an underscore is refused unless it is
   listed for its file with a reason (``PRIVATE_USES``, empty today); and a call spelled
   ``getattr``, ``setattr`` or ``delattr`` whose name is not fixed text is refused on any
   object unless it is listed for its file (``COMPUTED_LOOKUPS``, two calls today). Two
   rules keep such a call from being made under a name the scan does not look for: those
   three names are refused wherever they are written other than as the function of a
   call (as a value, under an import alias, as a whole text, in a class pattern), and
   none of the six lookup built-ins (those three, ``hasattr``, ``vars``, ``dir``) may be
   defined, assigned, imported or taken as a parameter in service code. A name that a
   file binds to more than one module is refused as well, unless it is listed for its
   file (one name today, for two first-party modules of ``a3_state``). An import made at
   run time whose module name is not written as text in the call is refused in every
   file unless the call is listed for its file (``COMPUTED_IMPORTS``, two calls today,
   each with a name that the same file assigns once as fixed text). The code of each listed
   attribute of a harmless module is read as far as Python code exists for it
   (``code_reach``), and what it names is nothing or is reviewed with a reason
   (``REVIEWED_REACH``). The deny tables stay as a second check: a program starter by
   name on any object, and the attributes of ``CAPABLE_ATTRIBUTES``, in every fixed-name
   form the reader follows. A function that imports by name may be written only as the
   function of a call under its own name, so that a call of it is seen wherever its name
   is written, and a file that is listed for ``importlib`` takes the listed loaders of
   it and no other. Hosts written
   after a scheme in shipped files that are neither Python nor Markdown are held to the
   same host table.
2. Broker structure (ADR 0046 point 5): two operations, both behind a spent one-shot
   approval. The send function is called from one method, which two operations of the
   dispatch table reach: ``send.approve_and_send`` (the owner's command) and
   ``send.execute``. Both spend an approval in the store first and send what the store
   returned. No other operation reaches it, and the table cannot be changed at run time.
3. Broker behaviour, over a test double for Google: no other operation name causes a
   send with any of the forged approval values the test tries; the approval is spent
   before the send request is made; no answer the test receives from any operation holds
   an approval identifier, which a caller of ``send.execute`` would need.
4. Router and operator. Neither package names the broker, its call path, its key or an
   operation, and neither writes the key of a broker request.
5. Plugin. Outside the broker the two operation names are written in two functions of the
   send module, as the fixed first argument of a broker call. The names of that module
   that can reach one of those calls are pinned: the owner's command handler, the three
   functions under it and the export list. A function, method, lambda, nested function,
   class or module-level value that reaches one is a failure; so is any other module that
   refers to one of those names, and any registration of the command other than the one
   ``register_command`` call. A name counts as referred to when it is written as a name,
   as an attribute or as a word inside any text (a dotted path in a text is a lookup by
   name), and the import list of the send module is pinned, so that no module that finds
   an object by its path is at hand there. The real tool and the real hook are also run on
   every platform against a recording broker: they ask for ``send.request`` and a draft
   only.
6. Developer tools. No service loads one; none imports a mail library, names the Gmail
   API, loads a module by a computed name or is excused from the rule for the mail sender
   of Hermes. A send-capable operation name is written by one tool, only where it is
   read (a loop over names, a comparison, a key); the name of such a loop is followed and
   is used as a key only (an index, a comparison, the first argument of a ``get``); and
   that tool holds no broker call. A deliver option, in an argument list or inside a
   longer text, is followed by a fixed target that is not mail. Docstrings of a tool, and
   a message that mentions an operation, are prose and are not judged by where they stand.
7. The detectors of items 1, 5 and 6 are run against broken copies made in memory (a
   method, a lambda, a nested function, a dotted path in a text, a second provider, a host
   in a constant of its own, a new import, a network module reached behind a harmless
   import, a program started through a from-import or a lookup by name in each service
   file, a private or unlisted attribute of a library module in each service file, a
   module handed on as an attribute chain or a call, text run through an attribute or a
   hook, a lookup by a computed name in each service file, one name for a library module
   and a first-party module in each service file, a lookup built-in under another
   meaning or another name in each service file, an importing function under another
   name, a module name that is computed, a job file with its targets on several lines, a
   shell script, a start script, a loop name handed to a call), so that each one is shown
   to fail when the property is broken in that way.

What the module reader follows (service code only). This is the whole list: a form that is
not in it is not followed, and what follows from that is in the next section.

- Import statements at any depth, and ``from module import name`` under any alias.
- An attribute chain on a name that stands for a module, also through a first-party module
  that holds it (``common.urllib.request``).
- A name that an import, an assignment to a plain name, a default of a parameter, a
  ``with`` item or a walrus binds to a module. Names are kept per file, not per scope: a
  name stands for every module that any scope of the file binds it to in one of these
  ways. A name that stands for more than one module is an offence, and while it is there
  each use of it is judged against each of them.
- ``getattr``, ``setattr`` and ``delattr`` with the name written as text in the call,
  whether the call is spelled as a bare name or as an attribute, and a keyword of a class
  pattern.
- ``importlib.import_module("fixed")``, ``__import__("fixed")`` and
  ``sys.modules["fixed"]``.
- A module as the first argument of ``getattr``, ``hasattr``, ``vars`` or ``dir``, when
  the call is written under the bare name and neither the file nor a first-party module
  it takes every name of gives that name another meaning.
- A module that stands as a value anywhere else (an argument, an element, a return value,
  the first argument of ``thing.getattr(module, "name")``), as a bare name, an attribute
  chain, such a call or such a subscript: it is reported where it is handed over, and
  what is done with it afterwards is not followed.
- Reported as not followable, and an offence unless listed: a lookup whose name is not
  fixed text, ``vars`` or ``dir`` of a module, ``module.__dict__``, any other use of
  ``sys.modules``, ``from library import *``, a name bound to more than one module, the
  built-ins ``eval``, ``exec``, ``compile``, ``breakpoint``, ``globals`` and ``locals`` as
  names, ``eval``, ``exec``, ``breakpoint`` and (but for ``re.compile``) ``compile`` as
  attributes of anything, and the attributes of ``REFLECTION_ATTRIBUTES``.

What this check does not show:

This file is a static review aid against a careless change: a new import, host, attribute
or send path fails here until someone has looked at it. It is not a proof, and it does not
hold against a hostile author of the service code. A person who writes service code in
order to get past these rules can do so, for example with one of the constructs named
below, and no test here would fail. The list holds the limits that are known; it does not
claim that there is no other.

- Hermes Agent is not read. The pinned Hermes loads the plugin, calls its hooks and tools,
  hands them its own objects, and has its own imports, lookups and channels. The built-in
  channels of Hermes are held by ``tests/test_security_config.py``
  (``MailSendPathTests``) against the baseline, and by the M7 clause of T-SEC-18 against
  the deployed configuration. Of a module of Hermes that the guard loads by a fixed name,
  the name and the attributes in use are pinned and nothing else is known.
- Nothing is run by the scan. What only exists when the code runs is not seen: a name
  assembled from pieces, a value read from the environment, a file or a request, the
  order in which two scopes bind one name. The behaviour tests (items 3 and 5) cover the
  paths and the inputs they drive, not every input.
- First-party modules. A first-party module that is handed on as a value (an argument,
  an element of a container, a default, a match subject) is not reported, so a library
  module that it holds can be reached through it unseen. A module taken by a from-import
  out of a first-party module is not known when the two files import each other. Both
  were found by the last review of this file and are left open.
- The word lists are deny lists. A mail service they do not name is held only by the
  allow lists of item 1, within the limits below.
- Hosts. Not seen: a host that is not written out as one text (joined from pieces, read
  from the environment, a file or request data; the routing proxy and the operator
  endpoint take their upstream addresses from the environment by design); a host name
  without a dot, with an underscore or in IPv6 form given without a scheme; a host inside
  a longer text without a scheme; and a host without a scheme in a file that is no Python
  (``curl host/path`` in a shell script), because such files are searched for hosts after
  a scheme only: a file name and a dotted key have the shape of a host there.
- What the network-capable files send. For the ten files of ``CAPABLE_MODULES`` that
  hold a network module, this file pins which files they are and which hosts they write,
  not their requests. A raw socket conversation with a mail server in one of them would
  not be seen.
- The bucket client of the state sync (``src/a3_state/bucket.py``). Its requests are
  pinned by host and by call site only, not by content: the two hosts that
  ``src/a3_state/config.py`` writes (Cloud Storage and the metadata server) and the two
  places that hand a request to its transport are listed, and nothing here reads the
  address, the method, the headers or the body of a request. The address is built at run
  time from the endpoint setting, which this file does not follow (the settings code
  accepts the default or a loopback address; that is tested in ``tests/state/``, not
  here). The transport of that file is its own (``urllib``, no redirect, no proxy), not
  the transport of the plugin tools. Every bucket in the M5 tests is a test double.
- Modules loaded under a name held in a constant. ``a3_memory/hooks.py`` and
  ``src/a3_state/registration.py`` each load one module of Hermes by a name that the file
  assigns once as fixed text (``COMPUTED_IMPORTS``). The module reader does not follow
  such a load: the name is pinned by a test, the attributes taken from the loaded module
  are not judged (four cron store functions called on the returned module; one function
  taken by a name held in a second constant), and code that is not read could assign
  another text to the constant at run time. The registration hands Hermes a deliver
  target for each cron job; the three targets written today are ``telegram`` and
  ``local``, and the text rules of this file are what holds a mail target there.
- Request sites. A transport reached under another name (``send = _transport``) is not
  counted as a request site.
- Modules and attributes. The rules follow the forms listed in the section above and no
  other:
  - a module or a capable object that reaches the code as data is not seen: an attribute
    of an object that is no module (``thing.helper.system`` is caught by the name
    ``system`` only; ``thing.lib.urlopen`` is not caught), a value out of a container, a
    return value of a call that is none of the followed forms, an argument a caller
    outside this repository passes in (Hermes hands the plugin its context object);
  - a name that is bound to a module in a way that is not in the list (a loop target, an
    unpacking assignment, ``except ... as``, an attribute of an object, a ``global`` set
    by another function) is not known to stand for it. The module is reported where it is
    handed over if it is written there as one of the followed expressions, and not
    otherwise;
  - names are kept per file, not per scope. A name that is a module in one scope and
    something that is no module in another is taken for the module in both, which reports
    too much. A name that followed forms bind to a library module and to a first-party
    module is refused and judged against both; a second binding in a form that is not
    followed is not known;
  - the six lookup built-ins are recognised by their names. Another meaning is seen only
    where the file, or a first-party module it takes every name of, defines, assigns,
    imports or takes as a parameter one of those names, written as that name. A meaning
    given from elsewhere at run time (an attribute set on the module of the built-ins or
    on a first-party module by code that is not read, such as Hermes) is not seen;
  - ``getattr``, ``setattr`` and ``delattr`` under another name are refused where the
    name is written as a name, an attribute, an import alias, a whole text or a class
    pattern. The name joined from pieces (``"get" + "attr"``), or one of the three
    reached as data, is not seen. ``hasattr``, ``vars`` and ``dir`` under another name
    (``look = vars``) are not refused: a module given to such a call is reported as
    handed over, an object that is no module is not;
  - an attribute of an object that a listed attribute returns or is, is not judged: a
    method, a class attribute, a base class (``uuid.UUID`` and ``logging.getLogger`` are
    judged as names; what can be reached from the object they give is not);
  - on an object that is no module, a name assembled at run time and looked up by a
    construct that is not in the list is not seen: ``vars(thing)[name]``,
    ``thing.__dict__[name]``, a format text with an attribute field
    (``"{0.name}".format(thing)``), a descriptor, ``__getattr__`` of a class;
  - text that is evaluated by code this file does not read: an annotation written as
    text is not parsed here, and the functions known to evaluate one
    (``typing.get_type_hints``, ``functools.singledispatch``) are refused by table, not
    by a rule that would find the next one;
  - a capable attribute taken out of a first-party module under a name of its own
    (``run = os.system`` in one module is reported there; ``from .that import run`` in
    another module is not reported a second time);
  - C extensions and the interpreter itself are not read.
- What an allowed attribute does when it is called. ``code_reach`` reads Python code
  only, through names it can resolve as globals; it does not read code written in C (most
  of ``os``, ``sys``, ``time``), calls made through an attribute of an object (it finds
  nothing in ``typing._eval_type`` or ``functools.singledispatch``, which are refused by
  table and allow list instead), or anything decided at run time. An empty result is no
  statement that the attribute is harmless, and ``os.kill``, a signal, or a file written
  where another program runs it would not be told apart from a harmless call (they fail
  today only because they are not in the allow list). ``os.kill`` is in the allow list
  since M5: the one call (``src/a3_state/restore.py``) passes signal 0, which asks
  whether a process exists and delivers nothing; the table holds the name, not the
  argument, so a second call with a real signal in service code would pass here.
- The tables. Allow lists and deny lists alike record what was read and reviewed on
  Python 3.14; none of them is a proof. The allow list of attributes is exact only for
  the forms the reader follows. The reasons in ``REVIEWED_REACH`` are one reading of the
  Python 3.14 source by the author of the table; nobody else has reviewed them. The
  reading of library code (``capable_holders``, ``code_reach``) was run on macOS only: on
  Linux or under another Python it may find something else, and may fail a test there.
- Documents. A Markdown document that tells a person to call a service is held to the
  deny lists only.
- Tests are read for imports and provider names only.
- Developer tools are outside "service code". They may start programs, so their imports,
  their computed uses of a module, the attributes they take and their request sites are
  not pinned; their hosts are (after a scheme only). A developer tool can start the real
  broker. What is shown for the tools is that none is written to deliver mail; a person
  who holds the broker key and states the owner's identity can cause a send (the accepted
  limit of ADR 0041). An operation name that a tool computes (taken out of the imported
  list of operations, joined from pieces, or cut out of a message) is not followed: the
  live Google runner passes the name it was given on to its broker client, and this file
  shows only that it writes no send operation as text. In the tool that writes the two
  names, a name is followed through the loop that goes over it and no further (not
  through a table it is a key of).
- Cron jobs. A committed cron job definition is read here as text (a deliver key that
  names mail). ``tests/test_security_config.py`` parses such files and applies the cron
  check of the baseline to them; neither reads the jobs Hermes stores at run time (M7).
- Hermes configuration files. ``tests/test_security_config.py`` takes a YAML file for a
  Hermes configuration by its name, its directory or its keys. A file that it recognises
  by none of them and that holds only a root-level platform block is not judged there,
  and is read here as text only.

Test doubles: ``FakeGoogle``, ``FakeClock`` and ``FakeHermes`` of ``harness.py``. No
network, no real account; every address is synthetic.
"""

from __future__ import annotations

import ast
import contextlib
import dis
import functools
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import types
import unittest
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest import mock

from a3_assistant import hermes_config, manifest, send_tools
from a3_assistant.common import HttpResponse
from a3_assistant.google_client import GoogleClient
from a3_broker.service import OPS, Broker, BrokerConfig, make_store
from a3_broker.store import Allowlist, ApprovalStore, Approver, StoreError

from .harness import (
    ACCESS_TOKEN,
    BROKER_KEY,
    FRIEND,
    GROUP_CHAT,
    OWNER_CHAT,
    OWNER_ID,
    SEND_PATH,
    STRANGER_ID,
    FakeClock,
    FakeGoogle,
    FakeHermes,
)

CHECK = "T-SEC-18"
ROOT = Path(__file__).resolve().parents[2]
THIS_FILE = "tests/security/test_only_send_path.py"
TESTS_PREFIX = "tests/"

# Not read: the planning package (records, evidence and quoted text, not code), a local copy
# of the Hermes source, the virtual environment, and lock files.
EXCLUDED_TOP_DIRS: frozenset[str] = frozenset({"planning"})
EXCLUDED_DIRS: frozenset[str] = frozenset({".artifacts", ".venv", "__pycache__"})
EXCLUDED_SUFFIXES: tuple[str, ...] = (".lock", ".pyc", ".pyo")
# Directories that hold shipped code or shipped text. A file in one of them is read as soon
# as it exists, tracked or not.
SOURCE_DIRS: tuple[str, ...] = (
    "src",
    "a3_assistant",
    "a3_memory",
    "scripts",
    "skills",
    "deploy",
    "laptop",
)
# Files that are not text may be images or documents; anything else that cannot be read as
# text fails the scan, so that a send path cannot hide in a file the scan skipped.
BINARY_SUFFIXES: frozenset[str] = frozenset(
    {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".mp4", ".mov"}
)

# The walk that replaces Git in a copy without it. It mirrors the ignore file by hand: no
# hidden directory, no hidden file but these templates, no build output, and no file with
# the name of a credential.
WALK_HIDDEN_FILES: frozenset[str] = frozenset(
    {
        ".env.example",
        ".gitignore",
        ".gitleaks.toml",
        ".python-version",
        ".gitattributes",
        ".dockerignore",
        ".gcloudignore",
    }
)
WALK_SKIPPED_DIRS: frozenset[str] = frozenset(
    {
        "node_modules",
        "venv",
        "env",
        "dist",
        "build",
        "htmlcov",
        "logs",
        "traces",
        "raw_logs",
        "raw_traces",
        "secrets",
        "credentials",
    }
)
WALK_SKIPPED_NAMES = re.compile(
    r"auth\.json\Z|google_token\.json\Z|tailscaled\.state\Z|id_(?:rsa|dsa|ecdsa|ed25519)\Z"
    r"|credentials.*\.json\Z|client_secret.*\.json\Z|application_default_credentials\.json\Z"
    r"|.*service[-_]account.*\.json\Z|.*\.(?:pem|key|p12|pfx|log|swp|swo)\Z|.*~\Z"
)

BROKER_GOOGLE = "src/a3_broker/google.py"
BROKER_SERVICE = "src/a3_broker/service.py"
BROKER_SERVER = "src/a3_broker/server.py"
BROKER_MAIN = "src/a3_broker/__main__.py"
BROKER_PREFIX = "src/a3_broker/"
MAIL_CLIENT = "a3_assistant/google_client.py"
BROKER_CLIENT = "a3_assistant/broker_client.py"
SEND_TOOLS = "a3_assistant/send_tools.py"
PLUGIN_ENTRY = "a3_assistant/__init__.py"
PLUGIN_MANIFEST = "a3_assistant/manifest.py"
# The baseline and its checker name mail protocols, variables, skills and deliver targets
# in order to refuse them.
BASELINE_FILES: frozenset[str] = frozenset(
    {"a3_assistant/hermes_config.py", "a3_assistant/isolation.py"}
)
# A Hermes configuration file must name the mail skills in order to disable them: the
# baseline requires it. In a YAML file of the Hermes deployment directory a list item that
# is exactly such a name is therefore not judged by the word rules; everything else in the
# file is. ``tests/test_security_config.py`` holds every such file to the baseline.
HERMES_CONFIG_DIR = "deploy/hermes/"
DISABLED_SKILL_ITEM = re.compile(
    r"^[ \t]*-[ \t]*[\"']?(?:"
    + "|".join(re.escape(name) for name in hermes_config.DISABLED_SKILLS)
    + r")[\"']?[ \t]*$",
    re.M,
)
# Tests that name mail providers in order to refuse them: this file and the baseline tests.
TESTS_NAMING_MAIL_PROVIDERS: frozenset[str] = frozenset(
    {THIS_FILE, "tests/test_security_config.py"}
)

# Tools that the owner or a developer runs by hand from ``scripts/``. They are not part of a
# service: no service imports one, and nothing starts one. They are read like every other
# file: the word rules, the mail-import rule and the host table apply to them unchanged.
# What a tool may do that service code may not is listed per tool in the three tables
# below, each entry with its reason, and asserted in ``DeveloperToolTests``. One difference
# holds for every tool and has no table: the allow lists for imports, for hosts written
# without a scheme and for request sites (``CAPABLE_MODULES``, ``NOT_HOSTS``,
# ``REQUEST_SITES``) are not applied, because a tool that may start a program can run any
# client anyway, and its file names and dotted keys change with ordinary edits.
# A new tool fails the scan until it is added here with its reason.
WORKFLOW_TOOL = "scripts/workflow.py"
LIVE_GATE_TOOL = "scripts/m4_live_gate.py"
LIVE_GOOGLE_TOOL = "scripts/m4_live_google.py"
CRON_CHECK_TOOL = "scripts/m6_cron_check.py"
WINDOW_TOOL = "scripts/m9_window.py"
PERFORMANCE_TOOL = "scripts/m9_performance.py"
RELEASE_TOOL = "scripts/build_release.py"
EXCERPTS_TOOL = "scripts/m10_evidence_excerpts.py"
DEVELOPER_TOOLS: dict[str, str] = {
    WORKFLOW_TOOL: "planning ledger tool: runs git and the check commands",
    LIVE_GATE_TOOL: (
        "laptop live runner for T-SEC-19 (ADR 0046 point 4): starts the pinned Hermes, the "
        "real broker over a fake Google, and a model recorder, all on loopback; it counts "
        "the broker operations of the run by name"
    ),
    LIVE_GOOGLE_TOOL: (
        "live runner for the clauses ADR 0035 carries to M4 (ADR 0046 point 3): the OAuth "
        "flow of the Google test account, then read and draft checks through the broker"
    ),
    CRON_CHECK_TOOL: (
        "laptop offline check of the M6 proactive jobs (ADR 0060 point 11): starts the "
        "pinned Hermes in a throwaway home, the real broker over a fake Google, the run-now "
        "operator endpoint and a dummy model, all on loopback; it counts the requests of the "
        "fake Google by kind and writes no send operation"
    ),
    "scripts/m8_common.py": (
        "shared helpers of the M8 deployed-acceptance tools (ADR 0080): runs gcloud commands "
        "and, with the operator's flag, osascript, open and tailscale on the laptop, through "
        "one Runner that is DRY_RUN by default; plain HTTP requests to the instance; JSON-lines "
        "records with the held keys redacted; no broker client"
    ),
    "scripts/m8_fault_drills.py": (
        "M8 fault drills on the deployed instance (T-REL-01): plans and runs the 44 cells "
        "through m8_common; its F08 helper long-polls the Telegram getUpdates API with the "
        "owner's token and confirms no update"
    ),
    "scripts/m8_restart_drill.py": (
        "M8 restart drill on the deployed instance (T-REL-05) through m8_common"
    ),
    "scripts/m8_grader_tasks.py": (
        "M8 grader-task runner (GT-01 to GT-26) over the public chat API through m8_common; "
        "the tasks ask for drafts only and the tool never approves a send"
    ),
    "scripts/m8_routing_log.py": (
        "M8 routing log command of video step 10 (T-ROUTE-18) and its offline checker, "
        "through m8_common"
    ),
    "scripts/m8_video_timer.py": (
        "M8 timed video dry run (T-VID-01): records the operator's key presses; no network"
    ),
    WINDOW_TOOL: (
        "owner-run window-end tool of M9 (TEST_PLAN Section 13): records the end of the "
        "48-hour window, exports the window evidence with fixed read-only gcloud commands and "
        "reconciles the export; it holds no broker call and writes nothing to the cloud"
    ),
    PERFORMANCE_TOOL: (
        "owner-run performance comparison tool of M9 (T-DOC-04): analyses a window export "
        "offline, sends timed chat requests to the deployed web chat API with the key from "
        "the environment, calls the local Ollama on loopback, and joins and scores the "
        "results; it holds no broker call and starts no program"
    ),
    RELEASE_TOOL: (
        "release tool of M10 (T-SUB-01, T-SUB-02, T-SUB-04): builds the submission ZIP from "
        "one commit with git archive and checks a ZIP for secret shapes; it holds no broker "
        "call and opens no network connection"
    ),
    EXCERPTS_TOOL: (
        "owner-run evidence excerpt tool of M10 (SUBMISSION_CHECKLIST Section 2, items 2 and "
        "8): reads the local window export and the stored evidence records and writes "
        "metadata-only excerpt files; standard library only, it starts no program, opens no "
        "connection and holds no broker call"
    ),
}
# What each tool may do beyond service code. Nothing here lets a tool import a mail
# library, name the Gmail API, name a mail program or pass a mail deliver target.
STARTS_PROGRAMS = "starts programs"
NAMES_SEND_OPERATIONS = "names the send-capable operations"
TOOL_EXEMPTIONS: dict[str, dict[str, str]] = {
    WORKFLOW_TOOL: {STARTS_PROGRAMS: "runs git and the check commands of the assignment"},
    LIVE_GATE_TOOL: {
        STARTS_PROGRAMS: "starts the pinned Hermes, the broker and the model recorder",
        NAMES_SEND_OPERATIONS: (
            "counts in the broker log of its run how often each of the two operations "
            "succeeded; the names are read as keys of that count: where a name or the "
            "loop name that goes through them stands, it is an index, a side of a "
            "comparison or the first argument of a get, and the tool holds no broker call"
        ),
    },
    LIVE_GOOGLE_TOOL: {
        STARTS_PROGRAMS: "starts the broker and the pinned Hermes for the idle run",
    },
    CRON_CHECK_TOOL: {
        STARTS_PROGRAMS: (
            "starts the pinned Hermes gateway and its version command, its own broker child "
            "and jobs child, the run-now operator endpoint, and the seed and registration "
            "commands of a3_state"
        ),
    },
    "scripts/m8_common.py": {
        STARTS_PROGRAMS: (
            "its Runner runs gcloud, and with the operator's flag osascript, open and tailscale "
            "on the laptop; DRY_RUN unless --live and --confirm are given"
        ),
    },
    "scripts/m8_fault_drills.py": {},
    "scripts/m8_restart_drill.py": {},
    "scripts/m8_grader_tasks.py": {},
    "scripts/m8_routing_log.py": {},
    "scripts/m8_video_timer.py": {},
    WINDOW_TOOL: {
        STARTS_PROGRAMS: (
            "runs date -u and the read-only gcloud commands of the window export (logging "
            "read, storage ls and cat, config get-value, the instance describe with a "
            "conditions-only format); its runner refuses any other command, and any command "
            "without --quiet, before it starts"
        ),
    },
    # Granted nothing beyond the reading every tool gets: it starts no program and names
    # no send-capable operation.
    PERFORMANCE_TOOL: {},
    RELEASE_TOOL: {
        STARTS_PROGRAMS: (
            "runs the read-only git commands rev-parse, ls-tree and archive to export one "
            "commit, and gitleaks dir and version over an extracted release"
        ),
    },
    # Reads and writes local files only; it is granted nothing beyond service code.
    EXCERPTS_TOOL: {},
}
# Modules outside the standard library and the service packages that a tool may load.
TOOL_IMPORTS: dict[str, dict[str, str]] = {
    LIVE_GATE_TOOL: {
        "tests": "the labeled fake Google of tests/security/harness.py, for its broker child"
    },
    LIVE_GOOGLE_TOOL: {
        "m4_live_gate": "reuses the configuration builder of the gate runner, by fixed name"
    },
    CRON_CHECK_TOOL: {
        "m4_live_gate": (
            "reuses the helpers of the gate runner (places, sandbox, processes, configuration, "
            "result file), by fixed name"
        ),
        "tests": "the labeled fake Google of tests/security/harness.py, for its broker child",
    },
    "scripts/m8_fault_drills.py": {
        "m8_common": "the shared helpers of the M8 tools, by fixed name from scripts/"
    },
    "scripts/m8_restart_drill.py": {
        "m8_common": "the shared helpers of the M8 tools, by fixed name from scripts/"
    },
    "scripts/m8_grader_tasks.py": {
        "m8_common": "the shared helpers of the M8 tools, by fixed name from scripts/"
    },
    "scripts/m8_routing_log.py": {
        "m8_common": "the shared helpers of the M8 tools, by fixed name from scripts/"
    },
    "scripts/m8_video_timer.py": {
        "m8_common": "the shared helpers of the M8 tools, by fixed name from scripts/"
    },
    WINDOW_TOOL: {
        "workflow": (
            "reuses the ASCII and secret-shape check of the planning ledger tool (safe_text), "
            "by fixed name, so that every file it writes passes workflow.py check"
        ),
    },
    RELEASE_TOOL: {
        "workflow": (
            "reuses the secret shapes (SECRET_PATTERNS) and the ASCII and secret-shape check "
            "(safe_text) of the planning ledger tool, by fixed name"
        ),
    },
}
# Hosts that only a developer tool writes.
TOOL_HOSTS: dict[str, dict[str, str]] = {
    LIVE_GOOGLE_TOOL: {
        "accounts.google.com": "OAuth consent page that the owner opens in a browser"
    },
    "scripts/m8_fault_drills.py": {
        "api.telegram.org": (
            "Telegram Bot API: the second getUpdates consumer of fault drill F08, run by the "
            "owner with the production token"
        )
    },
}
# Files with a runnable suffix that name a developer tool and start nothing, by exact path.
TOOL_NAMING_RECORDS: dict[str, str] = {
    "ATTRIBUTION_MANIFEST.json": (
        "the attribution manifest of T-INT-01: lists every file adapted from an outside "
        "source, a developer tool among them (scripts/m8_routing_log.py); it starts no "
        "program and configures none"
    ),
    "RELEASE_MANIFEST.json": (
        "written by scripts/build_release.py at the root of the submission ZIP only: the "
        "digest list of every file, the tools among them; it starts no program and "
        "configures none, and it is read here when the offline checks run in an extracted "
        "release (T-SUB-03)"
    ),
}
# Files that can start a program or configure one that does.
RUNNABLE_SUFFIXES: tuple[str, ...] = (
    ".sh",
    ".bash",
    ".zsh",
    ".service",
    ".plist",
    ".template",
    ".yaml",
    ".yml",
    ".json",
    ".cfg",
    ".conf",
    ".ini",
)
RUNNABLE_NAMES: frozenset[str] = frozenset({"Dockerfile", "Makefile", "Procfile"})

MODULE = "<module>"
LAMBDA = "<lambda>"
SEND_FUNCTION = "send_message"
SEND_URL_NAME = "SEND_URL"
GMAIL_BASE_NAME = "GMAIL_BASE_URL"
DELIVER_METHOD = "_deliver"

# The operations of the dispatch table that can end in the send call. Pinned: a third
# one, or one that stops spending an approval, must fail here. ADR 0046 point 5 keeps
# both; evidence says two operations, both behind a spent one-shot approval, never one.
OWNER_OPERATION = "send.approve_and_send"
SEND_CAPABLE_OPS: frozenset[str] = frozenset({OWNER_OPERATION, "send.execute"})
# Any text that holds the tail of one of the two names, however it is cased or joined.
SEND_OPERATION_TEXT = re.compile(r"approve.?and.?send|send.?execute", re.I)

# A path or a method name of the Gmail API that makes a message leave or appear in a
# mailbox: messages.send, drafts.send, messages.import, messages.insert, the upload and
# batch variants.
SEND_ENDPOINT = re.compile(
    r"/send\b|\w:send\b|messages/import|messages/insert|upload/gmail|batch/gmail", re.I
)
GOOGLE_HOST = "googleapis.com"
OPERATION_NAME = re.compile(r"(?:send|gmail|calendar)\.[a-z_]+\Z")

# Modules that deliver or fetch mail: the standard library ones and the usual packages.
MAIL_MODULES: frozenset[str] = frozenset(
    {
        "smtplib",
        "smtpd",
        "imaplib",
        "poplib",
        "nntplib",
        "mailbox",
        "aiosmtplib",
        "aiosmtpd",
        "aioimaplib",
        "imapclient",
        "yagmail",
        "redmail",
        "envelopes",
        "flask_mail",
        "sendgrid",
        "mailgun",
        "mailjet_rest",
        "postmark",
        "postmarker",
        "sparkpost",
        "mailersend",
        "mailchimp_transactional",
        "sib_api_v3_sdk",
        "brevo_python",
        "resend",
        "agentmail",
        "exchangelib",
        "O365",
        "msgraph",
        "azure",
        "boto3",
        "botocore",
        "googleapiclient",
        "google",
    }
)
# Mail protocols, mail programs and the mail link scheme, as words in any text. The three
# protocol names need a non-letter before them, so that "multimap" is not a finding.
MAIL_WORD = re.compile(
    r"(?<![a-z])smtp|(?<![a-z])imap|(?<![a-z])pop3|poplib|nntplib|sendmail|msmtp|himalaya"
    r"|mailx|\bmutt\b|swaks|mailto:",
    re.I,
)
# The ways the Hermes command line and a Hermes configuration name a mail send: the
# operator command, a deliver option, a mail deliver target, a deliver key whose value
# names mail, and the variables of the email platform and of the relay.
#
# - The operator command is ``hermes``, any options with or without a value, then ``send``
#   (``hermes send``, ``hermes -p default send``).
# - A deliver option is a finding unless the value that follows is one target the checker
#   allows (``hermes_config.ALLOWED_DELIVER_WORDS`` and ``ALLOWED_DELIVER_PLATFORMS``),
#   alone: in a shell line (``--deliver local``, ``--deliver=telegram``) or as the next
#   item of a Python argument list (``"--deliver", "local"``). ``--deliver=email``,
#   ``--deliver local,email`` and a value held in a variable are findings. The target may
#   end a sentence or a quoted text (``... --deliver local.``), so that a docstring or a
#   message that describes the option is no finding.
# - A deliver key names mail on its own line, in a flow list that may run over several
#   lines, or in the list items on the lines that follow it.
_DELIVER_TARGET = r"(?:local|origin|telegram(?::[-\w]+)*)"
_DELIVER_OPTION_OK = (
    rf"(?:(?:=|[ \t]+)[\"']?{_DELIVER_TARGET}[\"']?\.?(?=[\s;|&)\"'`]|\Z)"
    rf"|[\"'],\s*[\"']{_DELIVER_TARGET}[\"'](?=\s*[,\])]))"
)
HERMES_MAIL_SENDER = re.compile(
    r"\bhermes(?:[ \t]+-{1,2}[\w-]+(?:[= \t]+[^\s-]\S*)?)*[ \t]+send\b"
    rf"|--deliver\b(?!{_DELIVER_OPTION_OK})"
    r"|(?<![\w.-])email:(?=\S)"
    r"|(?:^|[\s{,\"'])(?:failure_)?deliver[\"']?[ \t]*[:=]"
    r"(?:[^\n#]*|[ \t]*\[[^\]]*|(?:[ \t]*(?:#[^\n]*)?\n[ \t]*-[^\n]*)+)\bemail\b"
    r"|EMAIL_(?:ADDRESS|PASSWORD|IMAP_HOST|SMTP_HOST|HOME_ADDRESS)|GATEWAY_RELAY_",
    re.M,
)
# Well-known services that deliver mail over an HTTP API, by host, and the names of their
# packages and of the usual mail libraries. A deny list: it shows that none of these is
# used, not that no such service is. "resend" is listed as a host only, because the word
# is ordinary English.
MAIL_PROVIDER_HOSTS: tuple[str, ...] = (
    "resend.com",
    "mailgun.net",
    "mailgun.org",
    "mailgun.com",
    "postmarkapp.com",
    "sendgrid.com",
    "sendgrid.net",
    "mailjet.com",
    "sparkpost.com",
    "sparkpostmail.com",
    "amazonses.com",
    "mandrillapp.com",
    "mailchimp.com",
    "brevo.com",
    "sendinblue.com",
    "mailersend.com",
    "smtp2go.com",
    "elasticemail.com",
    "mailtrap.io",
    "zeptomail.com",
    "agentmail.to",
    "graph.microsoft.com",
    "outlook.office365.com",
    "outlook.office.com",
)
MAIL_PROVIDER_WORDS: tuple[str, ...] = (
    "sendgrid",
    "mailgun",
    "mailjet",
    "postmark",
    "postmarker",
    "sparkpost",
    "mailersend",
    "mandrill",
    "mailchimp_transactional",
    "sendinblue",
    "sib_api_v3_sdk",
    "brevo",
    "smtp2go",
    "elasticemail",
    "mailtrap",
    "zeptomail",
    "agentmail",
    "amazonses",
    "sesv2",
    "aiosmtplib",
    "aiosmtpd",
    "aioimaplib",
    "imapclient",
    "yagmail",
    "redmail",
    "exchangelib",
    "flask_mail",
)
MAIL_PROVIDER = re.compile(
    "|".join(
        (
            *(rf"(?<![a-z0-9-]){re.escape(host)}(?![a-z0-9-])" for host in MAIL_PROVIDER_HOSTS),
            *(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])" for word in MAIL_PROVIDER_WORDS),
            # The mail API and the mail relay of a cloud provider, by the shape of the host.
            r"(?<![a-z0-9-])email(?:-smtp)?(?:-fips)?\.[a-z0-9-]+\.amazonaws\.com",
        )
    ),
    re.I,
)

# Every host that shipped Python code writes out, with what it is for. A new host fails the
# scan until it is added here, whatever service it belongs to.
KNOWN_HOSTS: dict[str, str] = {
    "gmail.googleapis.com": "Gmail API: mail read and draft, and the broker's one send address",
    "www.googleapis.com": "Calendar API",
    "oauth2.googleapis.com": "access token refresh inside the broker",
    "api.tavily.com": "web search",
    "api.open-meteo.com": "weather forecast",
    "geocoding-api.open-meteo.com": "place lookup for the weather",
    "chatgpt.com": "default cloud model endpoint of the routing proxy",
    "storage.googleapis.com": (
        "Cloud Storage JSON API: the bucket of the state sync (a3_state), the default of "
        "its endpoint setting; no mail API"
    ),
    "metadata.google.internal": (
        "metadata server of the instance: issues the service-account token that the "
        "state sync sends to Cloud Storage; the default of its endpoint setting"
    ),
    "127.0.0.1": "loopback: broker, router, operator endpoint, local model",
    "localhost": "loopback",
    # M7, the start supervisor and the web UI.
    "secretmanager.googleapis.com": (
        "Secret Manager REST API: the start supervisor reads the secrets of the instance, "
        "read only, the default of its endpoint setting; no mail API"
    ),
    "0.0.0.0": "listen address of the web UI inside the container; opens no connection",
    "local-tailscaled.sock": (
        "Host header of the request to the local API of tailscaled over its Unix socket; "
        "no network host"
    ),
}
URL_HOST = re.compile(r"[a-z][a-z0-9+.-]*://([a-z0-9](?:[a-z0-9.-]*[a-z0-9])?)", re.I)
# A text that is, as a whole, a host: a dotted name whose last label starts with a letter,
# or an IPv4 address, with or without the dot that ends a fully qualified name, a port
# and a path. This is how a host is written when it is kept in its own constant or given
# bare to a connection. Space around the text is not part of it.
BARE_HOST = re.compile(
    r"((?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z][a-z0-9-]*[a-z0-9]|\d{1,3}(?:\.\d{1,3}){3})"
    r"\.?(?::\d{1,5})?(?:/\S*)?\Z",
    re.I,
)
# Texts of service code that have the shape of a host and are none. A new text of that
# shape fails the scan until it is a known host or is listed here with what it is. A
# broker operation name (``send.request``) has the shape too; those are not listed one by
# one: the names of the dispatch table are excluded as a set, and that table is pinned.
NOT_HOSTS: dict[str, str] = {
    "response.created": "event name of the Responses API stream (routing proxy)",
    "response.completed": "event name of the Responses API stream (routing proxy)",
    "response.failed": "event name of the Responses API stream (routing proxy)",
    "approvals.mode": "configuration key named in a finding of the isolation check",
    "cron.jobs": "configuration key named in a finding of the isolation check",
    "plugins.disabled": "configuration key named in a finding of the isolation check",
    "plugins.enabled": "configuration key named in a finding of the isolation check",
    "skills.disabled": "configuration key named in a finding of the isolation check",
    "deadlines.json": "file name of the deadline store of the published skill",
    "MEMORY.md": "file name of a Hermes memory file that the memory plugin reads (a3_memory)",
    "USER.md": "file name of a Hermes memory file that the memory plugin reads (a3_memory)",
    "SOUL.md": "file name of the persona file in the Hermes home (a3_state policy and seed)",
    "auth.json": "file name of the Hermes sign-in state in the snapshot set of a3_state",
    "state.db": "file name of a Hermes database in the snapshot set of a3_state",
    "config.yaml": "file name in the list of what the snapshot set of a3_state leaves out",
    "gateway.lock": "file name in the list of what the snapshot set of a3_state leaves out",
    "gateway.pid": "file name in the list of what the snapshot set of a3_state leaves out",
    "processes.json": "file name in the list of what the snapshot set of a3_state leaves out",
    "a3-state.sock": "file name of the Unix socket of the marker service (a3_state)",
    "restore-result.json": "file name of the restore record of the state sync",
    "begin.json": "object name of the begin record of a snapshot in the bucket",
    "manifest.json": "object name of the manifest of a snapshot in the bucket",
    # M6, the proactive jobs (a3_assistant/proactive.py).
    "deliveries.db": (
        "file name of the Hermes cron delivery queue that the proactive jobs read read-only "
        "to record delivery outcomes"
    ),
    "executions.db": (
        "file name of the Hermes cron execution ledger that the proactive jobs read read-only "
        "to record delivery outcomes"
    ),
    "watcher-state.json": "file name of the watcher state in the plugin data directory",
    # M7, the start supervisor.
    "plugin.yaml": "file name of a plugin manifest that the supervisor looks for in the image",
    "client.json": "file name of the Google client file that the supervisor writes for the broker",
    "token.json": "file name of the Google token file that the supervisor writes for the broker",
    "jobs.json": "file name of the Hermes cron store that the supervisor reads for its report",
    "tailscaled.sock": "file name of the Unix socket of tailscaled",
    "tailscaled.state": "file name of the node state of tailscaled",
    "ts-up.key": "file name of the short-lived key file that tailscale up reads",
    "127.0.0.1:1055": "default address of the SOCKS5 listener of tailscaled, on loopback",
    "uv.lock": "file name of the Hermes lockfile, hashed for the version line of the supervisor",
    "cpu.stat": "file name of the cgroup CPU counters that the supervisor reads (T-DEP-01)",
    "memory.current": "file name of the cgroup memory counter that the supervisor reads",
    "memory.max": "file name of the cgroup memory limit that the supervisor reads",
    "memory.peak": "file name of the cgroup peak memory that the supervisor reads",
    "daily-sweep.json": (
        "file name of the notes of the watcher's sweep of missed daily slots in the plugin "
        "data directory"
    ),
}
# Hosts written in shipped files that are neither Python nor Markdown, beyond KNOWN_HOSTS.
CONFIG_FILE_HOSTS: dict[str, str] = {
    "www.apple.com": (
        "document type address in the header of the launchd property list template; "
        "nothing connects to it"
    ),
    # M7: the Dockerfile and the attribution manifest. Build-time downloads and the
    # documentation addresses of attribution lines; the running instance connects to none.
    "github.com": "the Hermes clone at build time, and source addresses of attribution lines",
    "sqlite.org": "the SQLite source download at build time, checked by its SHA-256",
    "sources.buildroot.net": "the mirror of the SQLite source at build time, same checksum",
    "tailscale.com": "documentation address in an attribution line",
    "cloud.google.com": "documentation address in an attribution line",
    "developers.google.com": "documentation address in an attribution line",
    "docs.tavily.com": "documentation address in an attribution line",
    "open-meteo.com": "documentation address in an attribution line",
}
DOCUMENT_SUFFIXES: tuple[str, ...] = (".md",)

# --- Allow lists for what service code imports and where it makes a request --------------

# Standard library modules that can neither open a connection, nor start a program, nor
# find an object by a name given as text. A module outside this list that service code
# imports must be listed for its file in CAPABLE_MODULES. A module of this list can still
# hold an attribute that does one of those things (``os.system``, ``sys.meta_path``,
# ``uuid._get_command_stdout``), and which of them do cannot be listed in full. "Harmless"
# therefore says only that the module may be imported; which of its attributes service
# code takes is held by the allow list ``LIBRARY_USES`` below, with the deny tables
# (``capability_of``) as a second check.
HARMLESS_MODULES: frozenset[str] = frozenset(
    {
        "__future__",
        "abc",
        "argparse",
        "atexit",
        "base64",
        "binascii",
        "bisect",
        "calendar",
        "collections",
        "collections.abc",
        "contextlib",
        "copy",
        "dataclasses",
        "datetime",
        "decimal",
        "enum",
        "errno",
        "fractions",
        "functools",
        "hashlib",
        "heapq",
        "hmac",
        "html",
        "html.parser",
        "io",
        "ipaddress",
        "itertools",
        "json",
        "logging",
        "math",
        "numbers",
        "os",
        "os.path",
        "pathlib",
        "queue",
        "random",
        "re",
        "secrets",
        "signal",
        "stat",
        "statistics",
        "string",
        "struct",
        "sys",
        "tempfile",
        "textwrap",
        "threading",
        "time",
        "traceback",
        "types",
        "typing",
        "unicodedata",
        "urllib.error",
        "urllib.parse",
        "uuid",
        "warnings",
        "weakref",
        "zoneinfo",
    }
)
# Every other module a service file imports or reaches, in any form (``ModuleReader``):
# file -> module -> why it is there. These are the files that hold a module that can open
# a connection (``urllib.request``, ``http.client``, ``http.server``, ``socket``, ``ssl``),
# load code by name (``importlib``) or build a mail message (``email.message``), and, since
# M5, the files that hold a module outside the harmless list for local work (``shutil``,
# ``sqlite3``, ``fcntl``). A file
# that newly imports or reaches such a module, and a new module in a listed file, fail
# the scan. An entry that starts with ``computed:`` is a use of a module that cannot be
# followed and is allowed for that file as it is pinned in the test.
_LISTENER = "listens on loopback; opens no connection of its own"
STATE_PREFIX = "src/a3_state/"
MEMORY_PREFIX = "a3_memory/"
STATE_BUCKET = "src/a3_state/bucket.py"
STATE_CONFIG = "src/a3_state/config.py"
STATE_RESTORE = "src/a3_state/restore.py"
STATE_SERVICE = "src/a3_state/service.py"
# The two hosts the state sync writes, both in its settings file.
STATE_HOSTS: frozenset[str] = frozenset({"storage.googleapis.com", "metadata.google.internal"})
STATE_MAIN = "src/a3_state/__main__.py"
STATE_REGISTRATION = "src/a3_state/registration.py"
MEMORY_HOOKS = "a3_memory/hooks.py"
CAPABLE_MODULES: dict[str, dict[str, str]] = {
    "a3_assistant/common.py": {
        "urllib.request": "the HTTP transport of the plugin tools; who uses it: REQUEST_SITES",
    },
    BROKER_CLIENT: {
        "urllib.request": "the transport of the broker client, to the broker on loopback",
    },
    "a3_assistant/source_report.py": {
        "http.client": "reports the source of a turn to the routing proxy on loopback",
        "socket": "the connection of that report",
    },
    "a3_assistant/guard.py": {
        "importlib": "loads two modules of Hermes by fixed name when it runs inside Hermes",
        "gateway.session_context": "module of Hermes: the platform of the running turn",
        "cron.execution_identity": "module of Hermes: tells a cron run from a chat turn",
    },
    "a3_assistant/deadline_tools.py": {
        "importlib.util": "loads the script of the deadline skill from its file",
        "computed: sys.modules": (
            "enters the loaded skill script in the module table under one private name and "
            "takes it out again when loading fails; reads no other module from the table"
        ),
    },
    MAIL_CLIENT: {
        "email.message": "builds the message of a draft and of the approved send; no network",
    },
    BROKER_SERVER: {"http.server": _LISTENER},
    "src/a3_router/server.py": {"http.server": _LISTENER},
    "src/a3_operator/server.py": {"http.server": _LISTENER, "socket": "socket options of it"},
    "src/a3_operator/run_now.py": {
        "http.client": "reads the answer of the Hermes job-run route",
        "socket": "the connection to that route on loopback",
    },
    "src/a3_router/upstreams.py": {
        "http.client": "the request to the local or the cloud model",
        "socket": "the connection to the model endpoint or to the configured proxy",
        "ssl": "TLS to the cloud model endpoint",
        "importlib": "loads the optional certificate bundle by fixed name",
        "certifi": "optional certificate bundle; absent in a default install",
    },
    # M5: the state sync (a3_state) and the memory source plugin (a3_memory). Each entry
    # was read in the file it names.
    STATE_BUCKET: {
        "urllib.request": (
            "the transport of the Cloud Storage client: one opener without redirect and "
            "without proxy; the only file of a3_state that opens a network connection"
        ),
        "http.client": "the exception type of a failed read of a bucket answer; no connection",
        "email.message": (
            "the type of the header argument in the signature of the redirect handler; no "
            "message is built and nothing is sent"
        ),
    },
    STATE_SERVICE: {
        "socket": (
            "the marker service and its client on a Unix domain socket in a private "
            "directory; no network address family is used"
        ),
    },
    STATE_MAIN: {
        "importlib": (
            "loads a3_state.seed and a3_state.registration by fixed name when their command is run"
        ),
        "computed: the name module stands for more than one module": (
            "two functions each bind the local name module, one to a3_state.seed and one "
            "to a3_state.registration; both are first-party and pinned in the test"
        ),
    },
    STATE_REGISTRATION: {
        "importlib": "loads the cron store module of Hermes (COMPUTED_IMPORTS)",
    },
    STATE_RESTORE: {
        "shutil": "removes its own staging directory tree after a restore; local files only",
    },
    "src/a3_state/snapshot.py": {
        "sqlite3": (
            "copies a database of the Hermes home with the online backup and checks the "
            "copy; local files only, no extension is loaded"
        ),
    },
    MEMORY_HOOKS: {
        "importlib": "loads the threat scanner module of Hermes (COMPUTED_IMPORTS)",
    },
    "a3_memory/sources.py": {
        "fcntl": "an advisory lock on the lock file of the memory source ledger",
    },
    # M6: the proactive features. Each entry was read in the file it names.
    "a3_assistant/ledger.py": {
        "fcntl": "an advisory lock on the lock file of each stream of the proactive ledgers",
    },
    # M7: the start supervisor and the web UI. Each entry was read in the file it names.
    "src/a3_supervisor/children.py": {
        "subprocess": (
            "starts and stops the helper processes of the instance (tailscaled, the router, "
            "the broker, the operator endpoint, the state commands and the Hermes gateway) "
            "from fixed command lists (ADR 0070 point 2); see SERVICE_PROGRAM_STARTERS"
        ),
    },
    "src/a3_supervisor/gcp.py": {
        "urllib.request": (
            "reads the metadata token, the secrets of the instance (Secret Manager) and the "
            "restart switch object (Cloud Storage); every request is a read"
        ),
    },
    "src/a3_supervisor/home.py": {
        "shutil": "copies both plugins and the installed skill from the image into the home",
    },
    "src/a3_supervisor/supervisor.py": {
        "http.client": "reads the /health answers of the helpers on loopback",
        "socket": "the status request to the marker service on its Unix socket",
        "platform": "the Python version of the version line; no connection",
    },
    "src/a3_supervisor/tailnet.py": {
        "http.client": "reads the status of tailscaled from its local API over a Unix socket",
        "socket": (
            "that Unix socket, and the one fresh request of T-REL-09 to the local model "
            "through the SOCKS5 listener of tailscaled on loopback"
        ),
    },
    "src/a3_web/server.py": {
        "http.server": "listens on the container port for the chat page, /health and proxies",
        "http.client": (
            "forwards a chat request to the Hermes API server and a run-now request to the "
            "operator endpoint, both on loopback"
        ),
    },
    "a3_assistant/proactive.py": {
        "sqlite3": (
            "reads the Hermes cron databases cron/executions.db and cron/deliveries.db "
            "read-only (mode=ro URI) to record the delivery outcome of a proactive record; "
            "local files only, no extension is loaded"
        ),
    },
}
# Imports made at run time whose module name is not written as text in the call: file ->
# the call as written -> (the name that holds the module name, the module, why). The scan
# refuses such a call in every file; these two are listed because the name is assigned
# once, as fixed text, in the same file, which the test checks. The reader does not follow
# the loaded module (see "What this check does not show").
COMPUTED_IMPORTS: dict[str, dict[str, tuple[str, str, str]]] = {
    MEMORY_HOOKS: {
        "importlib.import_module(SCANNER_MODULE)": (
            "SCANNER_MODULE",
            "tools.threat_patterns",
            "module of Hermes: the threat scanner that screens a memory entry before it is "
            "shown; absent outside Hermes, and then the rule of the plugin decides alone",
        ),
    },
    STATE_REGISTRATION: {
        "importlib.import_module(self.MODULE_NAME)": (
            "MODULE_NAME",
            "cron.jobs",
            "module of Hermes: the cron store, of which the adapter calls list_jobs, "
            "create_job, update_job and remove_job; absent outside Hermes",
        ),
    },
}
# Modules of CAPABLE_MODULES that can open a connection to another host.
OUTBOUND_MODULES: frozenset[str] = frozenset({"urllib.request", "http.client", "socket", "ssl"})

# Every place in service code that hands a request to the HTTP transport of the tools:
# (file, code, called name, method as written) -> what it is. A call of ``request_json``
# or of a name that ends in ``transport`` is such a place. A new one, and a changed
# method, fail the scan.
REQUEST_SITES: dict[tuple[str, str, str, str], str] = {
    ("a3_assistant/common.py", "request_json", "transport", "method"): (
        "the shared JSON request helper: passes on what its caller gave"
    ),
    (BROKER_CLIENT, "BrokerClient.call", "self._transport", "'POST'"): (
        "one broker operation, to the broker address on loopback"
    ),
    (MAIL_CLIENT, "GoogleClient._call", "request_json", "method"): (
        "the request method of the Google client; its callers are pinned above"
    ),
    ("a3_assistant/search_tools.py", "_search", "request_json", "'POST'"): "web search query",
    ("a3_assistant/weather_tools.py", "_forecast", "request_json", "'GET'"): (
        "place lookup and forecast"
    ),
    (BROKER_GOOGLE, "deadline_transport.bounded", "transport", "method"): (
        "wraps the transport of the broker with a deadline: passes on what it was given"
    ),
    (BROKER_GOOGLE, "TokenSource._refresh", "self._transport", "'POST'"): ("access token refresh"),
    (BROKER_GOOGLE, SEND_FUNCTION, "request_json", "'POST'"): "the one send request",
    (BROKER_SERVICE, "build_broker", "deadline_transport", "transport"): (
        "builds the wrapped transport; makes no request"
    ),
    # M5. The transport of the bucket client is its own, not the transport of the tools;
    # its attribute has the same name, so the two calls are request sites by the rule.
    (STATE_BUCKET, "MetadataTokenProvider._fetch", "self._transport", "'GET'"): (
        "reads the service-account token from the metadata endpoint"
    ),
    (STATE_BUCKET, "GcsBucket._send", "self._transport", "method"): (
        "one Cloud Storage call (upload, download, list, delete, stat) to the storage "
        "endpoint, with the method its caller in the same class gave"
    ),
}

# Ways to start another program.
PROCESS_MODULES: frozenset[str] = frozenset({"subprocess", "pty", "multiprocessing", "pexpect"})
# Names under which the standard library starts a program or forks the process. A name is
# matched as a whole, with or without leading underscores (``os._execvpe``).
PROCESS_ATTRIBUTES = re.compile(
    r"_*(?:system|popen|exec[lv]p?e?|spawn[lv]p?e?f?|posix_spawnp?|startfile|fork|forkpty"
    r"|remote_exec|create_subprocess_(?:exec|shell))\Z"
)
STARTS_A_PROGRAM = "starts a program"
LOADS_BY_NAME = "finds or loads a module by a name given as text"
REACHES_OTHER_CODE = "reaches the names of other code"
RUNS_TEXT = "runs text or built code"
# Attributes of a harmless module that do what the harmless list excludes, other than the
# program starters, which are found by name: (module, attribute) -> what it can do. An
# attribute of another harmless module that is the same object (``collections.abc`` holds
# the function type of ``types``) is found by identity. The module table ``sys.modules``
# is not here: the module reader follows a read of it with a fixed key and reports every
# other use of it.
CAPABLE_ATTRIBUTES: dict[tuple[str, str], str] = {
    ("sys", "meta_path"): LOADS_BY_NAME,
    ("sys", "path_hooks"): LOADS_BY_NAME,
    ("sys", "path_importer_cache"): LOADS_BY_NAME,
    ("sys", "_getframe"): REACHES_OTHER_CODE,
    ("sys", "_getframemodulename"): REACHES_OTHER_CODE,
    ("sys", "_current_frames"): REACHES_OTHER_CODE,
    ("sys", "_current_exceptions"): REACHES_OTHER_CODE,
    ("sys", "settrace"): REACHES_OTHER_CODE,
    ("sys", "setprofile"): REACHES_OTHER_CODE,
    ("threading", "settrace"): REACHES_OTHER_CODE,
    ("threading", "setprofile"): REACHES_OTHER_CODE,
    ("threading", "settrace_all_threads"): REACHES_OTHER_CODE,
    ("threading", "setprofile_all_threads"): REACHES_OTHER_CODE,
    ("typing", "get_type_hints"): RUNS_TEXT,
    ("typing", "ForwardRef"): RUNS_TEXT,
    ("typing", "evaluate_forward_ref"): RUNS_TEXT,
    ("types", "FunctionType"): RUNS_TEXT,
    ("types", "LambdaType"): RUNS_TEXT,
    ("types", "CodeType"): RUNS_TEXT,
    ("typing", "_eval_type"): RUNS_TEXT,
    ("functools", "singledispatch"): RUNS_TEXT,
    ("functools", "singledispatchmethod"): RUNS_TEXT,
    ("sys", "breakpointhook"): RUNS_TEXT,
    ("sys", "__breakpointhook__"): RUNS_TEXT,
    ("uuid", "_get_command_stdout"): STARTS_A_PROGRAM,
    ("uuid", "getnode"): STARTS_A_PROGRAM,
    ("uuid", "uuid1"): STARTS_A_PROGRAM,
}
# Modules whose objects are not harmless wherever they are reached: an attribute of a
# harmless module that was defined in one of them (by ``__module__``, leading underscores
# dropped) is judged like the module itself.
CAPABLE_HOMES: frozenset[str] = frozenset(
    {
        *PROCESS_MODULES,
        "posixsubprocess",
        "socket",
        "ssl",
        "http",
        "asyncio",
        "socketserver",
        "smtplib",
        "ftplib",
        "xmlrpc",
        "importlib",
        "frozen_importlib",
        "frozen_importlib_external",
        "imp",
        "pkgutil",
        "runpy",
        "pydoc",
        "inspect",
        "gc",
        "ctypes",
        "pickle",
        "code",
    }
)
# The deny tables above cannot be complete: ``uuid._get_command_stdout`` starts any program
# and was in none of them. What holds the class is therefore an allow list. Every attribute
# that service code takes by a fixed name from a module that is not first-party, in any of
# the forms ``ModuleReader.attribute_uses`` reads, is listed here: module -> the attributes
# service code uses today. An attribute that is not listed fails the scan until it is looked
# at and added, whatever it does, and the test holds the table to exactly what is used.
# The modules of ``CAPABLE_MODULES`` are in the table too; which file may hold such a
# module is pinned there, which of its attributes are used is pinned here.
#
# Added with M5 (a3_state and a3_memory), each read where it is used:
# - ``os``: ``kill`` is called once, with signal 0, to ask whether the process that owns
#   a staging directory is alive (the test holds the argument); ``link`` installs a
#   seeded profile file under its final name only if none is there; ``chmod``,
#   ``fchmod``, ``umask``, ``mkdir`` and ``makedirs`` make private files and
#   directories; ``access``, ``W_OK`` and ``X_OK`` ask whether the parent of the home can
#   hold the staging directory; ``lstat``, ``listdir``, ``scandir``, ``read`` and the
#   open flags walk and read the files of the snapshot set; ``geteuid`` checks the owner
#   of the socket directory.
# - ``os.path``: ``abspath``, ``realpath``, ``isdir`` and ``lexists`` judge local paths.
# - ``shutil.rmtree`` removes the staging directory of a restore.
# - ``sqlite3``: ``connect``, ``Connection``, ``Error`` and the two lock codes copy and
#   check a local database.
# - ``fcntl``: ``flock`` with ``LOCK_EX`` and ``LOCK_UN`` locks the ledger of a3_memory.
# - ``socket.AF_UNIX``: the marker service socket; ``stat.S_ISSOCK`` recognises it.
# - ``email.message.Message``: an annotation in the bucket client, see CAPABLE_MODULES.
# - ``signal.Signals`` names the stop signal in a log line; ``types.FrameType`` is the
#   annotation of the handler. ``calendar.timegm`` and ``time.strptime`` read time
#   stamps; ``tempfile.gettempdir`` is the fallback place of the run-time directory;
#   ``functools.partial`` binds the arguments of a bucket read for a retry;
#   ``errno.EXDEV``, ``enum.Enum``, ``collections.abc.Collection``, ``typing.IO`` and
#   ``typing.TypeVar`` are a constant, a base class and annotations.
LIBRARY_USES: dict[str, frozenset[str]] = {
    "__future__": frozenset({"annotations"}),
    "argparse": frozenset({"ArgumentParser", "Namespace"}),
    "atexit": frozenset({"register"}),
    "base64": frozenset({"b64decode", "urlsafe_b64decode", "urlsafe_b64encode"}),
    "binascii": frozenset({"Error"}),
    "calendar": frozenset({"timegm"}),
    "certifi": frozenset({"where"}),
    "collections": frozenset({"OrderedDict", "deque"}),
    "collections.abc": frozenset(
        {"Callable", "Collection", "Iterable", "Iterator", "Mapping", "Sequence"}
    ),
    "contextlib": frozenset({"contextmanager"}),
    "cron.execution_identity": frozenset({"current_cron_execution"}),
    "dataclasses": frozenset({"dataclass", "field", "replace"}),
    "datetime": frozenset({"UTC", "date", "datetime", "time", "timedelta", "tzinfo"}),
    "email.message": frozenset({"EmailMessage", "Message"}),
    "enum": frozenset({"Enum"}),
    "errno": frozenset({"EXDEV"}),
    "fcntl": frozenset({"LOCK_EX", "LOCK_UN", "flock"}),
    "functools": frozenset({"partial", "wraps"}),
    "gateway.session_context": frozenset({"get_session_env"}),
    "hashlib": frozenset({"sha256"}),
    "hmac": frozenset({"compare_digest"}),
    "html": frozenset({"unescape"}),
    "html.parser": frozenset({"HTMLParser"}),
    "http": frozenset({"client"}),
    "http.client": frozenset({"HTTPConnection", "HTTPException", "HTTPResponse"}),
    "http.server": frozenset({"BaseHTTPRequestHandler", "ThreadingHTTPServer"}),
    "importlib": frozenset({"import_module", "util"}),
    "importlib.util": frozenset({"module_from_spec", "spec_from_file_location"}),
    "io": frozenset({"BufferedReader", "BytesIO", "RawIOBase"}),
    "ipaddress": frozenset({"IPv4Address", "IPv6Address", "ip_address"}),
    "json": frozenset({"JSONDecodeError", "dumps", "loads"}),
    "logging": frozenset({"INFO", "getLogger"}),
    "math": frozenset({"ceil", "isfinite", "nan"}),
    "os": frozenset(
        {
            "cpu_count",
            "O_APPEND",
            "O_CLOEXEC",
            "O_CREAT",
            "O_EXCL",
            "O_NOFOLLOW",
            "O_NONBLOCK",
            "O_RDONLY",
            "O_RDWR",
            "O_WRONLY",
            "W_OK",
            "X_OK",
            "access",
            "chmod",
            "close",
            "environ",
            "fchmod",
            "fdopen",
            "fstat",
            "fsync",
            "getenv",
            "geteuid",
            "getgid",
            "getpid",
            "getuid",
            "kill",
            "killpg",
            "link",
            "listdir",
            "lstat",
            "makedirs",
            "mkdir",
            "open",
            "path",
            "pathsep",
            "read",
            "replace",
            "scandir",
            "stat",
            "umask",
            "unlink",
            "urandom",
            "write",
        }
    ),
    "os.path": frozenset({"abspath", "exists", "isdir", "islink", "lexists", "realpath"}),
    "pathlib": frozenset({"Path"}),
    "platform": frozenset({"python_version"}),
    "queue": frozenset({"Empty", "Full", "Queue"}),
    "re": frozenset({"I", "IGNORECASE", "M", "Pattern", "compile", "escape"}),
    "secrets": frozenset({"compare_digest", "token_hex"}),
    "shutil": frozenset({"copy2", "copytree", "ignore_patterns", "rmtree"}),
    "signal": frozenset({"SIGINT", "SIGKILL", "SIGTERM", "Signals", "signal"}),
    "socket": frozenset(
        {
            "AF_INET6",
            "AF_UNIX",
            "SHUT_RDWR",
            "SOCK_STREAM",
            "create_connection",
            "getaddrinfo",
            "socket",
        }
    ),
    "sqlite3": frozenset({"Connection", "Error", "SQLITE_BUSY", "SQLITE_LOCKED", "connect"}),
    "ssl": frozenset({"SSLContext", "create_default_context"}),
    "stat": frozenset({"S_IMODE", "S_ISDIR", "S_ISREG", "S_ISSOCK"}),
    "struct": frozenset({"pack"}),
    "subprocess": frozenset({"DEVNULL", "PIPE", "Popen", "TimeoutExpired"}),
    "sys": frozenset(
        {
            "dont_write_bytecode",
            "exc_info",
            "exception",
            "executable",
            "exit",
            "maxsize",
            "modules",
            "stderr",
            "stdout",
        }
    ),
    "tempfile": frozenset({"gettempdir", "mkstemp"}),
    "threading": frozenset({"Event", "Lock", "Thread", "Timer", "local"}),
    "time": frozenset(
        {
            "gmtime",
            "monotonic",
            "monotonic_ns",
            "perf_counter",
            "sleep",
            "strftime",
            "strptime",
            "time",
            "time_ns",
        }
    ),
    "types": frozenset({"FrameType", "MappingProxyType", "ModuleType"}),
    "typing": frozenset(
        {"Any", "IO", "Literal", "NamedTuple", "Protocol", "TextIO", "TypeVar", "cast"}
    ),
    "unicodedata": frozenset({"category", "normalize"}),
    "urllib": frozenset({"error", "parse", "request"}),
    "urllib.error": frozenset({"HTTPError", "URLError"}),
    "urllib.parse": frozenset({"quote", "urlencode", "urlsplit"}),
    "urllib.request": frozenset(
        {"HTTPRedirectHandler", "ProxyHandler", "Request", "build_opener", "urlopen"}
    ),
    "uuid": frozenset({"uuid4"}),
    "weakref": frozenset({"WeakSet"}),
    "zoneinfo": frozenset({"ZoneInfo"}),
}
# A name of a library module that starts with an underscore is private to that module and is
# refused wherever it is taken, listed above or not, unless it is listed here for the file
# that takes it: file -> ``module.name`` -> why. No service file takes one today.
PRIVATE_USES: dict[str, dict[str, str]] = {}
# The attributes of ``LIBRARY_USES`` whose own code, read by ``code_reach``, names a module
# that starts programs, opens connections or loads code, or a built-in that runs text:
# (module, attribute) -> what was found and why it is accepted. Each entry was read in the
# source of Python 3.14.
REVIEWED_REACH: dict[tuple[str, str], str] = {
    ("argparse", "ArgumentParser"): (
        "its messages pass through gettext, whose c2py builds the plural rule of an installed "
        "message catalogue with exec; the text is read from a catalogue file of the system, "
        "not from an argument, and service code installs no catalogue"
    ),
    ("dataclasses", "dataclass"): (
        "builds the methods of the decorated class with exec from the field names of the "
        "class statement, and reads its annotations through inspect and annotationlib; the "
        "text is made from the class body, which this file reads as code"
    ),
    ("logging", "getLogger"): (
        "Logger.__reduce__ imports pickle to raise PicklingError for a logger that is not "
        "registered; nothing is pickled or loaded"
    ),
    ("pathlib", "Path"): (
        "Path.as_uri and Path.from_uri take pathname2url and url2pathname out of "
        "urllib.request, which turn a path into text and back; no connection is opened"
    ),
    ("typing", "NamedTuple"): (
        "reads the annotations of the class body through annotationlib, which evaluates a "
        "deferred annotation of that class; the annotations are code this file reads"
    ),
}
# Reviewed reaches that the library code makes only from a given Python version on. The
# suite runs under Python 3.13 and 3.14 (SPEC constraint 7); in 3.13, Path.as_uri and
# Path.from_uri build the URI text themselves and name nothing of urllib.request. Below that
# version the entry is not required to reach: anything that reaches is still required to be
# reviewed, on every version.
REVIEWED_REACH_SINCE: dict[tuple[str, str], tuple[int, int]] = {("pathlib", "Path"): (3, 14)}
# Calls spelled ``getattr``, ``setattr`` or ``delattr`` whose attribute name is not written
# as fixed text, on any object: file -> the call as written -> why. Such a call can take
# any attribute of whatever it is given, so each one that is written under one of those
# names is pinned (``lookup_mentions`` refuses the ways to write them under another).
COMPUTED_LOOKUPS: dict[str, dict[str, str]] = {
    "a3_assistant/guard.py": {
        "getattr(guard, name)": (
            "register_hooks takes each hook method of the guard object, which is no module, "
            "by a name out of the fixed tuple HOOK_NAMES"
        ),
    },
    MEMORY_HOOKS: {
        "getattr(importlib.import_module(SCANNER_MODULE), SCANNER_FUNCTION, None)": (
            "entry_screen takes the scan function of the threat scanner module of Hermes "
            "by the name in SCANNER_FUNCTION, which the file assigns once as fixed text "
            "(scan_for_threats); the module is the listed one of COMPUTED_IMPORTS"
        ),
    },
}
# Files that may start a program: the developer tools that are listed for it.
PROGRAM_STARTERS: frozenset[str] = frozenset(
    name for name, granted in TOOL_EXEMPTIONS.items() if STARTS_PROGRAMS in granted
)
# Service files that may start a program, with the reason (M7). The mail-program check of
# ``test_no_code_starts_a_mail_program`` applies to them as to the developer tools.
SERVICE_PROGRAM_STARTERS: dict[str, str] = {
    "src/a3_supervisor/children.py": (
        "the start supervisor of the container starts its helper processes from fixed "
        "command lists (ADR 0070 point 2); a test override of the lists is read from the "
        "instance configuration, which only the deployer sets"
    ),
}
# The one tool that may write the names of the send-capable operations.
SEND_OPERATION_NAMERS: frozenset[str] = frozenset(
    name for name, granted in TOOL_EXEMPTIONS.items() if NAMES_SEND_OPERATIONS in granted
)
DYNAMIC_IMPORTERS: frozenset[str] = frozenset({"import_module", "__import__"})
DYNAMIC_CODE: frozenset[str] = frozenset(
    {"getattr", "setattr", "eval", "exec", "globals", "locals", "vars", "compile", "__import__"}
)
DYNAMIC_ATTRIBUTES: frozenset[str] = frozenset(
    {
        "__dict__",
        "__getattribute__",
        "__globals__",
        "__class__",
        "__doc__",
        "__builtins__",
        "import_module",
    }
)

MAIL: dict[str, Any] = {
    "to": [FRIEND],
    "subject": "Lunch on Friday",
    "body": "Noon at the usual place?",
}
OWNER: dict[str, str] = {"platform": "telegram", "user_id": OWNER_ID, "chat_id": OWNER_CHAT}
STRANGER: dict[str, str] = {
    "platform": "telegram",
    "user_id": STRANGER_ID,
    "chat_id": STRANGER_ID,
}

DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


# --- Which files are read -----------------------------------------------------------------


def kept(relative: str) -> bool:
    """True for a file the scan reads: outside the planning package, the local Hermes copy,
    the virtual environment and the caches, and not a lock file."""
    parts = relative.split("/")
    if parts[0] in EXCLUDED_TOP_DIRS or any(part in EXCLUDED_DIRS for part in parts[:-1]):
        return False
    return not relative.endswith(EXCLUDED_SUFFIXES)


def _git_listing(root: Path, *arguments: str) -> list[str] | None:
    """One read-only ``git ls-files`` call under ``root``; None when Git cannot answer."""
    try:
        done = subprocess.run(  # noqa: S603 - fixed arguments, read-only
            ["git", "-C", str(root), "ls-files", "-z", *arguments],
            capture_output=True,
            check=False,
            timeout=60,
            stdin=subprocess.DEVNULL,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    return [name for name in done.stdout.decode("utf-8", "replace").split("\0") if name]


def git_files(root: Path) -> list[str] | None:
    """Tracked files under ``root``, and files of the source directories that are not
    tracked yet and not ignored. None when ``root`` is not in a Git checkout, when Git is
    missing, or when Git tracks nothing there (a copy placed inside another repository)."""
    tracked = _git_listing(root, "--cached")
    if not tracked:
        return None
    fresh = _git_listing(root, "--others", "--exclude-standard", "--", *SOURCE_DIRS) or []
    return sorted({*tracked, *fresh})


def walk_files(root: Path) -> list[str]:
    """Every file under ``root`` that the ignore file would let Git track, found without
    Git. A file is listed by its name only; nothing is opened here."""
    found: list[str] = []
    for folder, folders, names in os.walk(root):
        folders[:] = sorted(
            name
            for name in folders
            if not name.startswith(".")
            and name not in WALK_SKIPPED_DIRS
            and not name.endswith(".egg-info")
        )
        for name in sorted(names):
            if name.startswith(".") and name not in WALK_HIDDEN_FILES:
                continue
            if WALK_SKIPPED_NAMES.match(name):
                continue
            found.append(Path(folder, name).relative_to(root).as_posix())
    return sorted(found)


def listed_files(root: Path) -> tuple[list[str], str]:
    """The files to read under ``root`` and how they were found: ``git`` or ``walk``."""
    names = git_files(root)
    source = "git"
    if names is None:
        names, source = walk_files(root), "walk"
    return [name for name in names if kept(name)], source


def read_texts(root: Path, names: Iterable[str]) -> tuple[dict[str, str], list[str]]:
    """``names`` read as text: relative path -> content, and the files that are not text.

    A file with a zero byte or that is not UTF-8, and a symbolic link, is not text. A
    name Git lists that is gone from the working tree is skipped.
    """
    texts: dict[str, str] = {}
    opaque: list[str] = []
    for relative in names:
        path = root / relative
        if path.is_symlink():
            opaque.append(relative)
            continue
        if not path.is_file():
            continue
        data = path.read_bytes()
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            opaque.append(relative)
            continue
        if "\0" in text:
            opaque.append(relative)
        else:
            texts[relative] = text
    return texts, opaque


@dataclass(frozen=True)
class Repository:
    """What the scan read: every text file, the files that are not text, and the source."""

    texts: dict[str, str]
    opaque: tuple[str, ...]
    source: str


@functools.cache
def repository() -> Repository:
    names, source = listed_files(ROOT)
    texts, opaque = read_texts(ROOT, names)
    return Repository(texts, tuple(opaque), source)


def is_test(relative: str) -> bool:
    return relative.startswith(TESTS_PREFIX)


@functools.cache
def text_files() -> dict[str, str]:
    """Every shipped text file (everything read that is not under ``tests/``)."""
    return {name: text for name, text in repository().texts.items() if not is_test(name)}


def _parsed(texts: Mapping[str, str]) -> dict[str, ast.Module]:
    return {
        name: ast.parse(text, name) for name, text in sorted(texts.items()) if name.endswith(".py")
    }


@functools.cache
def python_trees() -> dict[str, ast.Module]:
    """Every shipped Python file, parsed: relative path -> tree."""
    return _parsed(text_files())


@functools.cache
def service_trees() -> dict[str, ast.Module]:
    """Every shipped Python file that is not a developer tool."""
    return {name: tree for name, tree in python_trees().items() if name not in DEVELOPER_TOOLS}


@functools.cache
def trees_of_tests() -> dict[str, ast.Module]:
    """Every Python file under ``tests/``, parsed."""
    return _parsed({name: text for name, text in repository().texts.items() if is_test(name)})


def tree_of(relative: str) -> ast.Module:
    return python_trees()[relative]


# --- Reading a tree -----------------------------------------------------------------------


@functools.cache
def nodes_of(tree: ast.Module) -> tuple[ast.AST, ...]:
    """Every node of a module, listed once. The trees are read many times over."""
    return tuple(ast.walk(tree))


def walk(tree: ast.AST) -> Iterable[ast.AST]:
    """``ast.walk``, from the stored list when ``tree`` is a whole module."""
    return nodes_of(tree) if isinstance(tree, ast.Module) else ast.walk(tree)


@functools.cache
def scoped_nodes(tree: ast.Module) -> tuple[tuple[str, ast.AST], ...]:
    return tuple(_scoped(tree))


def scoped(tree: ast.AST) -> Iterable[tuple[str, ast.AST]]:
    """Every node with the code it is written in: ``Class.method``, ``function``,
    ``function.inner``, ``function.<lambda>`` or ``<module>``. A definition belongs to
    the scope around it; what is inside a lambda belongs to the lambda."""
    return scoped_nodes(tree) if isinstance(tree, ast.Module) else _scoped(tree)


def _scoped(tree: ast.AST) -> Iterator[tuple[str, ast.AST]]:
    def visit(node: ast.AST, scope: str) -> Iterator[tuple[str, ast.AST]]:
        for child in ast.iter_child_nodes(node):
            yield scope, child
            inner = scope
            if isinstance(child, DEFINITIONS):
                inner = child.name if scope == MODULE else f"{scope}.{child.name}"
            elif isinstance(child, ast.Lambda):
                inner = LAMBDA if scope == MODULE else f"{scope}.{LAMBDA}"
            yield from visit(child, inner)

    return visit(tree, MODULE)


def mention_kind(node: ast.AST, name: str) -> str | None:
    """How ``node`` refers to ``name``, in any way a program can: None when it does not."""
    if isinstance(node, ast.Name) and node.id == name:
        return "name"
    if isinstance(node, ast.Attribute) and node.attr == name:
        return "attribute"
    if isinstance(node, ast.alias) and name in (node.name, node.asname):
        return "import"
    if isinstance(node, ast.Constant) and node.value == name:
        return "text"
    if isinstance(node, DEFINITIONS):
        return "definition" if node.name == name else None
    if isinstance(node, (ast.keyword, ast.arg)) and node.arg == name:
        return "argument"
    return None


def mentions(tree: ast.AST, name: str) -> list[tuple[str, str]]:
    """Sorted ``(scope, kind)`` of every reference to ``name`` in ``tree``."""
    found = [(scope, mention_kind(node, name)) for scope, node in scoped(tree)]
    return sorted((scope, kind) for scope, kind in found if kind is not None)


@functools.cache
def mentioned_names(tree: ast.AST) -> frozenset[str]:
    """Every name ``tree`` refers to in one of the ways ``mention_kind`` knows."""
    return frozenset(identifiers(tree) | set(strings(tree)))


def files_mentioning(name: str, trees: Mapping[str, ast.Module] | None = None) -> list[str]:
    chosen = python_trees() if trees is None else trees
    return [relative for relative, tree in chosen.items() if name in mentioned_names(tree)]


@functools.cache
def _module_strings(tree: ast.Module) -> tuple[str, ...]:
    return tuple(
        node.value
        for node in nodes_of(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    )


def strings(tree: ast.AST) -> list[str]:
    """Every text constant, docstrings and the fixed parts of f-strings included."""
    if isinstance(tree, ast.Module):
        return list(_module_strings(tree))
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    ]


def identifiers(tree: ast.AST) -> set[str]:
    """Every name the code uses or defines: variables, attributes, functions, arguments."""
    found: set[str] = set()
    for node in walk(tree):
        if isinstance(node, ast.Name):
            found.add(node.id)
        elif isinstance(node, ast.Attribute):
            found.add(node.attr)
        elif isinstance(node, DEFINITIONS):
            found.add(node.name)
        elif isinstance(node, (ast.arg, ast.keyword)) and node.arg:
            found.add(node.arg)
        elif isinstance(node, ast.alias):
            found.update(part for part in (node.name, node.asname) if part)
    return found


def static_imports(tree: ast.AST) -> list[str]:
    """Absolute module names of the import statements; a relative import is first-party."""
    names: list[str] = []
    for node in walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.append(node.module)
    return names


@functools.cache
def is_library_module(name: str) -> bool:
    """True when ``name`` is a module of the standard library (``urllib.request``), false
    for a name inside one (``urllib.parse.urlsplit``). Nothing but the standard library
    package that would hold it is imported to find out."""
    if name.split(".")[0] not in sys.stdlib_module_names:
        return False
    try:
        parent = name.rpartition(".")[0]
        if parent and (not is_library_module(parent) or not _is_package(parent)):
            # ``os`` is no package and still holds one module under a dotted name.
            return name == "os.path"
        return importlib.util.find_spec(name) is not None
    except Exception:  # noqa: BLE001 - a module that cannot be found is not one
        return False


def _is_package(name: str) -> bool:
    """True when the standard library module ``name`` is a package. A top-level module is
    asked of the import system without being loaded."""
    spec = importlib.util.find_spec(name)
    return spec is not None and spec.submodule_search_locations is not None


def parents_of(tree: ast.AST) -> dict[int, ast.AST]:
    """Each node of ``tree`` (by identity) with the node it is written in."""
    return {id(child): parent for parent in walk(tree) for child in ast.iter_child_nodes(parent)}


# --- Modules reached without an import statement of their own -----------------------------
#
# ``import urllib.parse`` binds the name ``urllib``, and ``urllib.request`` is an attribute
# of that package as soon as any module of the process has imported it. An import list read
# from the import statements alone is therefore no allow list. The reader below follows
# every name of a file that stands for a module and reports each module that is reached
# through it, whatever the form:
#
# - an attribute chain (``urllib.request.urlopen``, ``logging.handlers``,
#   ``urllib.request.http.client``), also through a first-party module that holds the
#   package (``common.urllib.request``);
# - a name imported out of a module that is itself a module (``from logging import os``,
#   ``from .common import urllib``, ``from .common import *``), under any alias;
# - a name the file assigns a module to (``u = urllib``, a default of a parameter);
# - ``getattr(module, "name")``, the result of ``importlib.import_module("fixed")`` and of
#   ``__import__("fixed")``, and ``sys.modules["fixed"]``;
# - a module that is used as a value (handed on, put in a list, returned), written as a
#   bare name or as any of the expressions above: it counts as reached when it is not
#   harmless, and is a computed use when it is. The first argument of ``getattr``,
#   ``hasattr``, ``vars`` and ``dir`` is not such a value when the call is the built-in:
#   written under its bare name, in a file that gives that name no other meaning. Under
#   any other spelling (``thing.getattr(module, "name")``) the module is handed over.
#
# What cannot be followed is reported as a computed use and is an offence in service code
# unless it is listed for the file in ``CAPABLE_MODULES``: ``getattr(module, name)`` with a
# name that is not fixed text, ``vars(module)``, ``module.__dict__``, any use of
# ``sys.modules`` other than a read with a fixed key, ``from library import *``, a harmless
# library module used as a value, a name that the file binds to more than one module, the
# reflection names of ``REFLECTION_ATTRIBUTES`` and ``REFLECTION_NAMES``, and a built-in
# that runs text taken as an attribute (``RUNNER_ATTRIBUTES``). The module docstring lists
# what the reader does not follow.
#
# Names are kept per file, not per scope: a name stands for every module that an import or
# an assignment in any scope of the file binds it to (``ModuleNames``). Where that is one
# module, the name is taken for it wherever the file uses it, also in a scope where it is
# something else, which reports too much. Where it is more than one (an alias that one
# function binds to ``uuid`` and another to a first-party module, or the two arms of a
# ``try`` statement), the name itself is an offence, and each use of it is judged against
# each of those modules, a library module first. Keeping only one of them reported too
# little: the last import won, and a first-party module is exempt from the attribute rules.
#
# A module of the standard library is looked at in two ways. Whether ``a.b`` is a module is
# asked of the import system without loading ``a.b`` (the package ``a`` is loaded). An
# attribute that is a module under another name (``os.sys``, ``urllib.request.http``) is
# found on the loaded module, and only modules that service code is allowed to import are
# loaded for that. First-party modules are never loaded here: their names are read from
# their source.

# Attributes and built-ins through which a module can be reached from an object that is
# none: the globals of a function, the loader of a module, the frame of a call. Service
# code uses none of them.
REFLECTION_ATTRIBUTES: frozenset[str] = frozenset(
    {
        "__globals__",
        "__builtins__",
        "__loader__",
        "__spec__",
        "__subclasses__",
        "__getattribute__",
        "__code__",
        "__closure__",
        "f_globals",
        "f_builtins",
        "f_locals",
        "f_back",
        "tb_frame",
        "gi_frame",
        "cr_frame",
        "ag_frame",
        # ``len.__self__`` is the module of the built-ins and ``os.open.__self__`` is the
        # module behind ``os``: a function gives the module it lives in.
        "__self__",
        "__func__",
        "__wrapped__",
    }
)
REFLECTION_NAMES: frozenset[str] = frozenset(
    {
        "globals",
        "locals",
        "eval",
        "exec",
        "compile",
        "breakpoint",
        "__builtins__",
        "__loader__",
        "__spec__",
    }
)
# The built-ins that run text or call a hook named by the environment, taken as an attribute
# of any object (``len.__self__.eval``, ``getattr(thing, "exec")``). ``compile`` is one of
# them except as the attribute of the module ``re``.
RUNNER_ATTRIBUTES: frozenset[str] = frozenset({"eval", "exec", "compile", "breakpoint"})
PATTERN_MODULE = "re"
SYSTEM_MODULE_TABLE = "sys.modules"
# How a use that cannot be followed is named in an offence and in ``CAPABLE_MODULES``.
COMPUTED_USE = "computed: "
# How a capable attribute of a harmless module is named in an offence.
CAPABLE_USE = "capable: "
MODULE_NAMESPACE = "__dict__"
NAMESPACE_READERS: frozenset[str] = frozenset({"vars", "dir"})


def module_name_of(relative: str) -> str:
    """The dotted name of a shipped Python file: ``src/a3_broker/google.py`` is
    ``a3_broker.google``, a package file is its package."""
    path = relative[len("src/") :] if relative.startswith("src/") else relative
    name = path[: -len(".py")].replace("/", ".")
    return name[: -len(".__init__")] if name.endswith(".__init__") else name


@functools.cache
def loadable_modules() -> frozenset[str]:
    """Standard library modules that may be loaded to look at their attributes: the harmless
    list and the listed modules of service code, which the services load anyway."""
    listed = {module for modules in CAPABLE_MODULES.values() for module in modules}
    return frozenset(
        module
        for module in (HARMLESS_MODULES | listed)
        if module.split(".")[0] in sys.stdlib_module_names
    )


@functools.cache
def library_attribute(module: str, name: str) -> str | None:
    """The module that ``module.name`` is, for a module of the standard library; None when
    it is none or when ``module`` may not be loaded to find out."""
    dotted = f"{module}.{name}"
    if is_library_module(dotted):
        return dotted
    if module not in loadable_modules():
        return None
    try:
        value = getattr(importlib.import_module(module), name, None)
    except Exception:  # noqa: BLE001 - a module that does not load has no attribute to follow
        return None
    return value.__name__ if isinstance(value, types.ModuleType) else None


# Values that many names share (small numbers, short texts): never compared by identity.
_PLAIN_VALUES = (bool, int, float, complex, str, bytes, tuple, frozenset, type(None))


def _library_object(module: str, name: str) -> object:
    """The object ``module.name`` of a harmless module; None when there is none or the
    module is not on the harmless list (no other module is loaded to look at it)."""
    if module not in HARMLESS_MODULES:
        return None
    try:
        return getattr(importlib.import_module(module), name, None)
    except Exception:  # noqa: BLE001 - a module that does not load has no attribute to judge
        return None


@functools.cache
def capable_objects() -> dict[int, str]:
    """The objects behind the capable attributes of the harmless modules, by identity: the
    program starters of ``os`` and ``sys`` and the entries of ``CAPABLE_ATTRIBUTES``."""
    found: dict[int, str] = {}
    for module in ("os", "sys"):
        for name in dir(importlib.import_module(module)):
            value = _library_object(module, name)
            if PROCESS_ATTRIBUTES.match(name) and not isinstance(value, _PLAIN_VALUES):
                found[id(value)] = STARTS_A_PROGRAM
    for (module, name), what in CAPABLE_ATTRIBUTES.items():
        value = _library_object(module, name)
        if not isinstance(value, _PLAIN_VALUES):
            found[id(value)] = what
    return found


@functools.cache
def capability_of(module: str | None, name: str) -> str | None:
    """What the attribute ``name`` of ``module`` can do that the harmless list excludes;
    None when nothing is known. The pair is judged, not the way it is written:

    - a name under which the standard library starts a program, on any object (``module``
      may be None: the base is no module or is not known);
    - an attribute of a harmless module that is the same object as a program starter of
      ``os`` or ``sys`` or as an entry of ``CAPABLE_ATTRIBUTES``, under whatever name and
      in whatever harmless module (looked at on the loaded module);
    - an attribute of a harmless module that was defined in a module of ``CAPABLE_HOMES``.

    A module outside the harmless list is judged as a module (``import_offences``), not
    attribute by attribute: only the first rule applies to it."""
    if PROCESS_ATTRIBUTES.match(name):
        return STARTS_A_PROGRAM
    if module not in HARMLESS_MODULES:
        return None
    value = _library_object(module, name)
    if value is None or isinstance(value, (*_PLAIN_VALUES, types.ModuleType)):
        return None
    same = capable_objects().get(id(value))
    if same is not None:
        return same
    home = getattr(value, "__module__", None)
    if isinstance(home, str):
        plain = home.lstrip("_")
        if plain.split(".")[0] in CAPABLE_HOMES or plain.startswith("urllib.request"):
            return f"is defined in {home}"
    return None


# Built-ins that take an attribute by a name given as text. ``hasattr`` is not one of them:
# it answers yes or no and hands nothing out.
ATTRIBUTE_LOOKUPS: frozenset[str] = frozenset({"getattr", "setattr", "delattr"})
# Built-ins that take a module as their first argument and whose result this reader judges.
# A call counts as one of them only when it is written under the bare name, in a file that
# gives that name no other meaning (``ModuleReader.rebound``).
FOLLOWED_CALLS: frozenset[str] = frozenset({"getattr", "hasattr", *NAMESPACE_READERS})
# The six built-ins that look a name up on an object or list its names. Service code gives
# none of them another meaning.
LOOKUP_BUILT_INS: frozenset[str] = ATTRIBUTE_LOOKUPS | FOLLOWED_CALLS


def called_name(node: ast.Call) -> str:
    """The last name of what a call calls: ``getattr`` for ``getattr(...)`` and for
    ``builtins.getattr(...)``; empty when it is neither a name nor an attribute. It says
    how the call is spelled, not which function is called."""
    called = node.func
    if isinstance(called, ast.Name):
        return called.id
    return called.attr if isinstance(called, ast.Attribute) else ""


def lookup_bindings(tree: ast.AST) -> list[tuple[str, str]]:
    """``(name, how)`` for every place where ``tree`` gives one of the six lookup built-ins
    another meaning: a definition (a method too), an assignment in any form, an import, a
    parameter. A call under that name is then not the built-in, and nothing here can say
    what it returns (``def hasattr(thing, name): return thing`` returns the module)."""
    found: list[tuple[str, str]] = []

    def note(name: str | None, how: str) -> None:
        if name in LOOKUP_BUILT_INS:
            found.append((str(name), how))

    for node in walk(tree):
        if isinstance(node, DEFINITIONS):
            note(node.name, "is defined")
        elif isinstance(node, ast.arg):
            note(node.arg, "is a parameter")
        elif isinstance(node, ast.alias):
            note(node.asname or node.name.split(".")[0], "is imported")
        elif isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
            note(node.id, "is assigned")
        elif isinstance(node, ast.Attribute) and not isinstance(node.ctx, ast.Load):
            note(node.attr, "is assigned as an attribute")
        elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)):
            note(node.name, "is assigned")
        elif isinstance(node, ast.MatchMapping):
            note(node.rest, "is assigned")
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            for name in node.names:
                note(name, "is assigned")
        elif isinstance(node, (ast.TypeVar, ast.ParamSpec, ast.TypeVarTuple)):
            note(node.name, "is defined")
    return found


def lookup_mentions(tree: ast.AST) -> list[str]:
    """Every place where ``tree`` names ``getattr``, ``setattr`` or ``delattr`` in another
    way than as the function of a call: as a value (``take = getattr``), under an import
    alias, as a text that is the name as a whole, or in a class pattern. A call made
    through such a name is not seen by ``computed_lookups``, so each of them is refused."""
    parents = parents_of(tree)
    found: list[str] = []
    for node in walk(tree):
        if isinstance(node, (ast.Name, ast.Attribute)):
            last = node.id if isinstance(node, ast.Name) else node.attr
            parent = parents.get(id(node))
            called = isinstance(parent, ast.Call) and parent.func is node
            if last in ATTRIBUTE_LOOKUPS and isinstance(node.ctx, ast.Load) and not called:
                found.append(f"{ast.unparse(node)} is used as a value")
        elif isinstance(node, ast.alias):
            if node.name in ATTRIBUTE_LOOKUPS and node.asname not in (None, node.name):
                found.append(f"{node.name} is imported as {node.asname}")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if node.value in ATTRIBUTE_LOOKUPS:
                found.append(f"{node.value} is named as a text")
        elif isinstance(node, ast.MatchClass):
            found.extend(
                f"{name} is taken by a class pattern"
                for name in node.kwd_attrs
                if name in ATTRIBUTE_LOOKUPS
            )
    return found


def _rank(module: str) -> tuple[bool, str]:
    """Orders the modules one name stands for: a library module before a first-party one."""
    return module.split(".")[0] in first_party_packages(), module


class ModuleNames(dict[str, str]):
    """Name -> module for the names of one file. A name that the file binds to more than
    one module keeps every one of them in ``every``; the entry of the mapping itself is
    the first of them by ``_rank``, a library module before a first-party one."""

    def __init__(self) -> None:
        super().__init__()
        self.every: dict[str, set[str]] = {}

    def bind(self, name: str, module: str) -> bool:
        """Adds ``module`` to what ``name`` stands for; true when that was not known."""
        known = self.every.setdefault(name, set())
        if module in known:
            return False
        known.add(module)
        self[name] = min(known, key=_rank)
        return True

    def all_of(self, name: str) -> tuple[str, ...]:
        """Every module ``name`` stands for, a library module first."""
        return tuple(sorted(self.every.get(name, ()), key=_rank))

    def several(self) -> list[str]:
        """The names that stand for more than one module."""
        return sorted(name for name, known in self.every.items() if len(known) > 1)


class ModuleReader:
    """Which modules each name of a shipped file stands for, and which modules a file
    reaches through those names. ``trees`` replaces shipped files by other copies."""

    def __init__(self, trees: Mapping[str, ast.Module] | None = None) -> None:
        self.trees: dict[str, ast.Module] = {**python_trees(), **(trees or {})}
        self._names: dict[str, ModuleNames] = {}

    def file_of(self, module: str) -> str | None:
        path = module.replace(".", "/")
        for candidate in (f"{path}.py", f"{path}/__init__.py", f"src/{path}.py"):
            if candidate in self.trees:
                return candidate
        candidate = f"src/{path}/__init__.py"
        return candidate if candidate in self.trees else None

    def attributes(self, module: str, name: str) -> tuple[str, ...]:
        """Every module that ``module.name`` may be; empty when it is none or cannot be
        told. More than one only for a first-party module that binds ``name`` to several."""
        own = self.file_of(module)
        if own is not None:
            bound = self.names(own).all_of(name)
            if bound:
                return bound
            inner = f"{module}.{name}"
            return (inner,) if self.file_of(inner) is not None else ()
        if module.split(".")[0] in sys.stdlib_module_names:
            found = library_attribute(module, name)
            return () if found is None else (found,)
        return ()

    def attribute(self, module: str, name: str) -> str | None:
        """The module that ``module.name`` is, the first by ``_rank`` when it may be
        several; None when it is none or cannot be told."""
        found = self.attributes(module, name)
        return found[0] if found else None

    def _imports(self, tree: ast.AST, relative: str, names: ModuleNames) -> None:
        for node in walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.asname:
                        names.bind(alias.asname, alias.name)
                    else:
                        names.bind(alias.name.split(".")[0], alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                base = self.import_base(node, relative)
                if base is None:
                    continue
                for alias in node.names:
                    if alias.name == "*":
                        source = self.file_of(base)
                        if source is not None:
                            for name, known in list(self.names(source).every.items()):
                                for module in sorted(known):
                                    names.bind(name, module)
                        continue
                    for target in self.attributes(base, alias.name):
                        names.bind(alias.asname or alias.name, target)

    def _assigned(self, tree: ast.AST, names: ModuleNames) -> bool:
        """Binds every name that is assigned a module; true when one was added. A name
        that already stands for another module keeps both."""
        added = False

        def bind(target: ast.AST, value: ast.AST | None) -> None:
            nonlocal added
            if value is None or not isinstance(target, (ast.Name, ast.arg)):
                return
            name = target.id if isinstance(target, ast.Name) else target.arg
            for module in self.modules_of(value, names):
                added = names.bind(name, module) or added

        for node in walk(tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    bind(target, node.value)
            elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)):
                bind(node.target, node.value)
            elif isinstance(node, (ast.withitem,)):
                if node.optional_vars is not None:
                    bind(node.optional_vars, node.context_expr)
            elif isinstance(node, ast.arguments):
                positional = [*node.posonlyargs, *node.args]
                for argument, default in zip(
                    positional[len(positional) - len(node.defaults) :], node.defaults, strict=True
                ):
                    bind(argument, default)
                for argument, optional in zip(node.kwonlyargs, node.kw_defaults, strict=True):
                    bind(argument, optional)
        return added

    def import_base(self, node: ast.ImportFrom, relative: str) -> str | None:
        """The module that ``from ... import`` takes its names out of, as a dotted name;
        None for a relative import in a tree whose path is not known."""
        if not node.level:
            return node.module or None
        package = module_name_of(relative) if relative else ""
        if relative and not relative.endswith("/__init__.py"):
            package = package.rpartition(".")[0]
        if not package:
            return None
        parts = package.split(".")
        parts = parts[: len(parts) - (node.level - 1)]
        return ".".join([*parts, *([node.module] if node.module else [])]) or None

    def names_for(self, tree: ast.AST, relative: str = "") -> ModuleNames:
        """The names of ``tree``: stored when it is the shipped file ``relative`` itself."""
        if relative and self.trees.get(relative) is tree:
            return self.names(relative)
        return self.names_of(tree, relative)

    def attribute_uses(
        self, tree: ast.AST, relative: str = ""
    ) -> list[tuple[str | None, str, str]]:
        """``(module, attribute, form)`` for every attribute that ``tree`` takes by a name
        written as fixed text, in each form the language has for it:

        - ``base.name`` ("attribute");
        - ``from base import name``, with or without an alias ("import");
        - ``getattr(base, "name")``, ``setattr`` and ``delattr`` with a fixed name, under
          any spelling of the call ("lookup");
        - a keyword of a class pattern, ``case object(name=found)`` ("pattern").

        ``module`` is the module the base stands for, None when it stands for none or is
        not known. A base that may stand for several modules gives one entry for each of
        them. One pair is judged the same in every form (``capability_of``)."""
        names = self.names_for(tree, relative)
        found: list[tuple[str | None, str, str]] = []
        for node in walk(tree):
            if isinstance(node, ast.Attribute):
                for module in self.modules_of(node.value, names) or (None,):
                    found.append((module, node.attr, "attribute"))
            elif isinstance(node, ast.ImportFrom):
                base = self.import_base(node, relative)
                found.extend((base, alias.name, "import") for alias in node.names)
            elif isinstance(node, ast.Call) and len(node.args) > 1:
                name = node.args[1]
                if (
                    called_name(node) in ATTRIBUTE_LOOKUPS
                    and isinstance(name, ast.Constant)
                    and isinstance(name.value, str)
                ):
                    for module in self.modules_of(node.args[0], names) or (None,):
                        found.append((module, name.value, "lookup"))
            elif isinstance(node, ast.MatchClass):
                found.extend((None, name, "pattern") for name in node.kwd_attrs)
        return found

    def capable_uses(self, tree: ast.AST, relative: str = "") -> list[tuple[str, str]]:
        """Sorted ``(attribute, what it can do)`` for every attribute that ``tree`` takes by
        a fixed name, in any form, and that carries a capability. The attribute is written
        ``module.name``, or ``.name`` when its base is no module or is not known."""
        found: set[tuple[str, str]] = set()
        for module, name, _ in self.attribute_uses(tree, relative):
            what = capability_of(module, name)
            if what is not None:
                found.add((f"{module or ''}.{name}", what))
        return sorted(found)

    def names(self, relative: str) -> ModuleNames:
        """Name -> module for every name of the shipped file ``relative`` that an import or
        an assignment binds to a module, in any scope of the file."""
        if relative not in self._names:
            self._names[relative] = self.names_of(self.trees[relative], relative, relative)
        return self._names[relative]

    def names_of(self, tree: ast.AST, relative: str = "", store: str = "") -> ModuleNames:
        names = ModuleNames()
        if store:
            # Stored before it is complete, so that two modules that import each other end.
            self._names[store] = names
        self._imports(tree, relative, names)
        for _ in range(8):
            if not self._assigned(tree, names):
                break
        return names

    def modules_of(self, node: ast.AST, names: ModuleNames) -> tuple[str, ...]:
        """Every module that the expression ``node`` may stand for, a library module first;
        empty when it stands for none. More than one only through a name that a file binds
        to several modules."""
        if isinstance(node, ast.Name):
            return names.all_of(node.id)
        if isinstance(node, ast.NamedExpr):
            return self.modules_of(node.value, names)
        if isinstance(node, ast.Attribute):
            return self._through(self.modules_of(node.value, names), node.attr)
        if isinstance(node, ast.Subscript):
            key = node.slice
            if (
                self.is_module_table(node.value, names)
                and isinstance(key, ast.Constant)
                and isinstance(key.value, str)
            ):
                return (key.value,)
            return ()
        if not isinstance(node, ast.Call):
            return ()
        last = called_name(node)
        first = node.args[0] if node.args else None
        fixed = first.value if isinstance(first, ast.Constant) else None
        if last in DYNAMIC_IMPORTERS and isinstance(fixed, str):
            whole = last == "import_module" or len(node.args) > 3 or bool(node.keywords)
            return (fixed if whole else fixed.split(".")[0],)
        if last == "getattr" and len(node.args) >= 2 and first is not None:
            name = node.args[1]
            if isinstance(name, ast.Constant) and isinstance(name.value, str):
                return self._through(self.modules_of(first, names), name.value)
        return ()

    def _through(self, bases: Iterable[str], name: str) -> tuple[str, ...]:
        found = {target for base in bases for target in self.attributes(base, name)}
        return tuple(sorted(found, key=_rank))

    def module_of(self, node: ast.AST, names: ModuleNames) -> str | None:
        """The module that the expression ``node`` stands for, the first by ``_rank`` when
        it may stand for several; None when it is none."""
        found = self.modules_of(node, names)
        return found[0] if found else None

    def is_module_table(self, node: ast.AST, names: ModuleNames) -> bool:
        return (
            isinstance(node, ast.Attribute)
            and node.attr == "modules"
            and "sys" in self.modules_of(node.value, names)
        )

    def rebound(
        self, tree: ast.AST, relative: str = "", seen: frozenset[str] = frozenset()
    ) -> frozenset[str]:
        """The lookup built-ins that ``tree`` gives another meaning, itself or by taking
        every name of a first-party module that does (``from .that import *``)."""
        found = {name for name, _ in lookup_bindings(tree)}
        for node in walk(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            if not any(alias.name == "*" for alias in node.names):
                continue
            base = self.import_base(node, relative)
            source = self.file_of(base) if base else None
            if source is not None and source not in seen:
                found |= self.rebound(self.trees[source], source, seen | {source})
        return frozenset(found)

    def reached(self, tree: ast.AST, relative: str = "") -> tuple[list[str], list[str]]:
        """``(modules, computed)``: every module ``tree`` reaches through a name that stands
        for a module, and every use that cannot be followed, as a short description."""
        names = self.names_for(tree, relative)
        parents = parents_of(tree)
        rebound = self.rebound(tree, relative)
        modules: set[str] = set()
        computed: set[str] = set()
        # A name that the file binds to more than one module: which of them a use means
        # depends on the scope and on the order at run time, which is not followed.
        computed.update(
            f"the name {name} stands for more than one module" for name in names.several()
        )
        # The reflection names, the namespace and the module table, taken in a form that is
        # no attribute chain: ``from sys import modules``, ``getattr(function,
        # "__globals__")``, a class pattern. What is done with the result is not followed.
        for holder, taken, form in self.attribute_uses(tree, relative):
            if taken in RUNNER_ATTRIBUTES and (taken != "compile" or holder != PATTERN_MODULE):
                computed.add(f"the attribute {taken}")
            if form == "attribute":
                continue
            if taken in REFLECTION_ATTRIBUTES:
                computed.add(f"the attribute {taken}")
            if holder is not None and taken == MODULE_NAMESPACE:
                computed.add(f"{holder}.{MODULE_NAMESPACE}")
            elif holder == "sys" and taken == "modules":
                computed.add(SYSTEM_MODULE_TABLE)
        for node in walk(tree):
            parent = parents.get(id(node))
            if isinstance(node, ast.Attribute) and node.attr in REFLECTION_ATTRIBUTES:
                computed.add(f"the attribute {node.attr}")
            elif isinstance(node, ast.Name) and node.id in REFLECTION_NAMES:
                computed.add(f"the built-in {node.id}")
            if isinstance(node, ast.alias) and isinstance(parent, ast.ImportFrom):
                # ``from logging import os``: the name taken out is a module itself.
                bound = names.all_of(node.asname or node.name)
                if bound and node.name != "*":
                    modules.update(bound)
                elif node.name == "*" and parent.level == 0 and parent.module:
                    if self.file_of(parent.module) is None:
                        computed.add(f"every name of {parent.module}")
            elif isinstance(node, ast.Attribute):
                for base in self.modules_of(node.value, names):
                    if node.attr == MODULE_NAMESPACE:
                        computed.add(f"{base}.{MODULE_NAMESPACE}")
                    elif base == "sys" and node.attr == "modules":
                        key = parent.slice if isinstance(parent, ast.Subscript) else None
                        if (
                            isinstance(parent, ast.Subscript)
                            and parent.value is node
                            and isinstance(key, ast.Constant)
                            and isinstance(key.value, str)
                        ):
                            modules.add(key.value)
                        else:
                            computed.add(SYSTEM_MODULE_TABLE)
                    else:
                        modules.update(self.attributes(base, node.attr))
            elif isinstance(node, ast.Call) and called_name(node) and node.args:
                # The lookup built-ins under any spelling of the call, ``getattr(...)`` and
                # ``builtins.getattr(...)`` alike: this reports more, never less. Whether
                # the module counts as handed over is decided below, and there only the
                # built-in itself is taken for a lookup.
                called = called_name(node)
                for base in self.modules_of(node.args[0], names):
                    if called in NAMESPACE_READERS:
                        computed.add(f"{called}({base})")
                    elif called in ATTRIBUTE_LOOKUPS and len(node.args) > 1:
                        name = node.args[1]
                        if (
                            called == "getattr"
                            and isinstance(name, ast.Constant)
                            and isinstance(name.value, str)
                        ):
                            modules.update(self.attributes(base, name.value))
                        else:
                            computed.add(f"{called}({base}, ...)")
        # A module handed on as a value, whatever expression stands for it: a bare name, an
        # attribute chain (``os.path.os``), a call (``__import__("os")``), a read of the
        # module table with a fixed key. What is done with it is not followed. It is not
        # handed on when an attribute is read from it, or when it is the first argument of
        # one of the four built-ins whose result is judged above: the call must be written
        # under the bare name, and the file must give that name no other meaning. A function
        # or a method that is merely called ``hasattr`` or ``getattr`` can return the module.
        for node in walk(tree):
            if not isinstance(node, (ast.Name, ast.Attribute, ast.Subscript, ast.Call)):
                continue
            if not isinstance(getattr(node, "ctx", None) or ast.Load(), ast.Load):
                continue
            found = [
                module for module in self.modules_of(node, names) if self.file_of(module) is None
            ]
            if not found:
                continue
            parent = parents.get(id(node))
            followed = (isinstance(parent, ast.Attribute) and parent.value is node) or (
                isinstance(parent, ast.Call)
                and isinstance(parent.func, ast.Name)
                and parent.func.id in FOLLOWED_CALLS
                and parent.func.id not in rebound
                and parent.args[:1] == [node]
            )
            if followed:
                continue
            for module in found:
                if module in HARMLESS_MODULES:
                    computed.add(f"{module} used as a value")
                else:
                    modules.add(module)
        return sorted(modules), sorted(computed)


def imported_modules(
    tree: ast.AST, relative: str = "", reader: ModuleReader | None = None
) -> list[str]:
    """Every module ``tree`` loads or reaches: by an import statement, by a fixed name
    handed to an import made at run time, and through a name that stands for a module
    (``ModuleReader.reached``). ``from urllib import request`` counts as ``urllib.request``:
    a name taken out of a standard library package is the module when it is one. A
    relative import is first-party and not listed. ``relative`` is the path of the file,
    which is needed to follow its relative imports."""
    names: list[str] = []
    for node in walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            for alias in node.names:
                inner = f"{node.module}.{alias.name}"
                names.append(inner if is_library_module(inner) else node.module)
    for call in dynamic_imports(tree):
        target = call.args[0] if call.args else None
        if isinstance(target, ast.Constant) and isinstance(target.value, str):
            names.append(target.value)
    reached, _ = (reader or ModuleReader()).reached(tree, relative)
    return [*names, *(module for module in reached if module not in names)]


def import_offences(trees: Mapping[str, ast.Module]) -> list[tuple[str, str]]:
    """Sorted ``(file, module)`` for every module a service file loads or reaches that is
    neither first-party, nor in ``HARMLESS_MODULES``, nor listed for that file in
    ``CAPABLE_MODULES``, for every use of a module that cannot be followed (reported as
    ``computed: ...``), and for every capable attribute that the file takes by a fixed
    name in any form (reported as ``capable: module.name: what it can do``)."""
    own = first_party_packages()
    reader = ModuleReader(trees)
    offences: set[tuple[str, str]] = set()
    for name, tree in trees.items():
        listed = CAPABLE_MODULES.get(name, {})
        for module in imported_modules(tree, name, reader):
            if module.split(".")[0] in own or module in HARMLESS_MODULES or module in listed:
                continue
            offences.add((name, module))
        _, computed = reader.reached(tree, name)
        offences.update(
            (name, f"{COMPUTED_USE}{use}")
            for use in computed
            if f"{COMPUTED_USE}{use}" not in listed
        )
        offences.update(
            (name, f"{CAPABLE_USE}{attribute}: {what}")
            for attribute, what in reader.capable_uses(tree, name)
        )
    return sorted(offences)


def program_starters(trees: Mapping[str, ast.Module]) -> set[str]:
    """The files of ``trees`` that can start a program: a file that loads or reaches a
    process module in any form, and a file that takes a program-starting attribute by a
    fixed name in any form (``os.system``, ``from os import system as run``,
    ``getattr(os, "popen")``, a class pattern)."""
    reader = ModuleReader(trees)
    found: set[str] = set()
    for name, tree in trees.items():
        loaded = imported_modules(tree, name, reader)
        if any(module.split(".")[0] in PROCESS_MODULES for module in loaded) or any(
            what == STARTS_A_PROGRAM for _, what in reader.capable_uses(tree, name)
        ):
            found.add(name)
    return found


# The attributes of ``importlib`` and its modules that service code takes, per file. A file
# that is listed for ``importlib`` in ``CAPABLE_MODULES`` is thereby allowed these and no
# other loader of that package.
IMPORTLIB_USES: dict[str, frozenset[str]] = {
    "a3_assistant/guard.py": frozenset({"importlib.import_module"}),
    "src/a3_router/upstreams.py": frozenset({"importlib.import_module"}),
    STATE_MAIN: frozenset({"importlib.import_module"}),
    STATE_REGISTRATION: frozenset({"importlib.import_module"}),
    MEMORY_HOOKS: frozenset({"importlib.import_module"}),
    "a3_assistant/deadline_tools.py": frozenset(
        {
            "importlib.util",
            "importlib.util.spec_from_file_location",
            "importlib.util.module_from_spec",
        }
    ),
}


def importlib_use_offences(trees: Mapping[str, ast.Module]) -> list[tuple[str, str]]:
    """Sorted ``(file, attribute)`` for every attribute of ``importlib`` or of one of its
    modules that a file takes by a fixed name, in any form, and that ``IMPORTLIB_USES``
    does not hold for that file."""
    reader = ModuleReader(trees)
    return sorted(
        {
            (name, f"{module}.{attribute}")
            for name, tree in trees.items()
            for module, attribute, _ in reader.attribute_uses(tree, name)
            if module is not None
            and module.split(".")[0] == "importlib"
            and f"{module}.{attribute}" not in IMPORTLIB_USES.get(name, frozenset())
        }
    )


UNLISTED_USE = "not listed: "
PRIVATE_USE = "private: "


def library_uses(
    trees: Mapping[str, ast.Module], reader: ModuleReader | None = None
) -> dict[tuple[str, str], set[str]]:
    """``(module, attribute)`` -> the files that take it, for every attribute that a file of
    ``trees`` takes by a fixed name, in any form ``ModuleReader.attribute_uses`` reads, from
    a module that is not first-party."""
    own = first_party_packages()
    reader = reader or ModuleReader(trees)
    found: dict[tuple[str, str], set[str]] = {}
    for name, tree in trees.items():
        for module, attribute, _ in reader.attribute_uses(tree, name):
            if module is not None and module.split(".")[0] not in own:
                found.setdefault((module, attribute), set()).add(name)
    return found


def library_use_offences(trees: Mapping[str, ast.Module]) -> list[tuple[str, str]]:
    """Sorted ``(file, what)`` for every attribute of a library module that a file takes and
    that is not allowed: a name that starts with an underscore and is not listed for that
    file in ``PRIVATE_USES`` (``private: module.name``), and any other name that
    ``LIBRARY_USES`` does not hold for the module (``not listed: module.name``)."""
    offences: set[tuple[str, str]] = set()
    for (module, attribute), files in library_uses(trees).items():
        dotted = f"{module}.{attribute}"
        for name in files:
            if attribute.startswith("_"):
                if dotted not in PRIVATE_USES.get(name, {}):
                    offences.add((name, f"{PRIVATE_USE}{dotted}"))
            elif attribute not in LIBRARY_USES.get(module, frozenset()):
                offences.add((name, f"{UNLISTED_USE}{dotted}"))
    return sorted(offences)


def computed_lookups(tree: ast.AST) -> list[str]:
    """Every call in ``tree`` that is spelled ``getattr``, ``setattr`` or ``delattr``, as a
    bare name or as an attribute of anything, whose attribute name is not a text written in
    the call, as it is written. The object does not matter: such a call takes whatever name
    it is given. A call of one of the three through another name is not found here;
    ``lookup_mentions`` refuses the ways to give them one."""
    found: list[str] = []
    for node in walk(tree):
        if not isinstance(node, ast.Call) or called_name(node) not in ATTRIBUTE_LOOKUPS:
            continue
        name = node.args[1] if len(node.args) > 1 else None
        if not (isinstance(name, ast.Constant) and isinstance(name.value, str)):
            found.append(ast.unparse(node))
    return found


def lookup_offences(trees: Mapping[str, ast.Module]) -> list[tuple[str, str]]:
    """Sorted ``(file, what)`` for every lookup by a computed name that ``COMPUTED_LOOKUPS``
    does not hold for the file, for every other meaning a file gives one of the six lookup
    built-ins (``lookup_bindings``), and for every mention of ``getattr``, ``setattr`` or
    ``delattr`` through which such a lookup could be made unseen (``lookup_mentions``)."""
    found: set[tuple[str, str]] = set()
    for name, tree in trees.items():
        listed = COMPUTED_LOOKUPS.get(name, {})
        found.update((name, call) for call in computed_lookups(tree) if call not in listed)
        found.update((name, f"{built_in} {how}") for built_in, how in lookup_bindings(tree))
        found.update((name, mention) for mention in lookup_mentions(tree))
    return sorted(found)


# --- What the code of a library attribute names --------------------------------------------
#
# The allow list says which attributes are used; this part reads what each of them is made
# of, as far as Python code exists for it. It is a reading aid for the review of the allow
# list, not a proof: see ``code_reach`` for what it follows.

# Modules that start programs, open connections, load code by name or run text, by their
# first name, leading underscores dropped.
REACH_MODULES: frozenset[str] = frozenset(
    {*CAPABLE_HOMES, "poplib", "imaplib", "nntplib", "telnetlib", "webbrowser", "posix", "nt"}
)
RUNNING_BUILT_INS: frozenset[str] = frozenset(
    {"eval", "exec", "compile", "__import__", "breakpoint"}
)
REACH_ATTRIBUTES = re.compile(
    r"(?:import_module|__import__|Popen|urlopen|create_connection|check_output|check_call"
    r"|getoutput|getstatusoutput|run_path|run_module)\Z"
)


def reaches_capable_module(name: str) -> bool:
    plain = name.lstrip("_")
    return plain.split(".")[0] in REACH_MODULES or plain.startswith("urllib.request")


def _codes_of(value: object, seen: set[int]) -> Iterator[tuple[types.CodeType, dict[str, Any]]]:
    """The code objects behind ``value`` with their globals: a function, what a method
    object, a property, a cached property or a partial wraps, and every such member of a
    class and of its bases outside the built-ins. Code written in C has none."""
    if id(value) in seen:
        return
    seen.add(id(value))
    value = getattr(value, "__func__", value)
    if isinstance(value, property):
        for part in (value.fget, value.fset, value.fdel):
            yield from _codes_of(part, seen)
    elif isinstance(value, (functools.cached_property, functools.partial)):
        yield from _codes_of(value.func, seen)
    elif isinstance(value, types.FunctionType):
        yield value.__code__, value.__globals__
        yield from _codes_of(getattr(value, "__wrapped__", None), seen)
    elif isinstance(value, type):
        for klass in value.__mro__:
            if klass.__module__ != "builtins":
                for member in list(vars(klass).values()):
                    if not isinstance(member, type):
                        yield from _codes_of(member, seen)


def _inner_codes(code: types.CodeType) -> Iterator[types.CodeType]:
    yield code
    for constant in code.co_consts:
        if isinstance(constant, types.CodeType):
            yield from _inner_codes(constant)


@functools.cache
def code_reach(module: str, name: str) -> dict[str, str]:
    """What the Python code behind the attribute ``name`` of the harmless module ``module``
    names, as ``what -> the code that names it``; empty when nothing was found.

    Followed: the code of the object and of every function and class it names as a global
    (also inside a list, tuple or dict held under a global name), and of every function
    and class it takes as ``module.name`` from a module it names as a global, in whatever
    module of the standard library that code is. Reported: an import statement of a module
    of ``REACH_MODULES``, such a module or an object defined in one named as a global, a
    built-in of ``RUNNING_BUILT_INS``, and an attribute named like a program starter or an
    importing function.

    Not followed: code written in C (``os.system`` has none to read), a call made through
    an attribute of an object (``self.handler.emit``, ``_lazy_annotationlib.ForwardRef``),
    a name built at run time, and what a subclass or a registered callback does."""
    found: dict[str, str] = {}
    seen: set[int] = set()
    todo: list[tuple[object, str]] = [(_library_object(module, name), f"{module}.{name}")]

    def judge(value: object, written: str, through: str) -> None:
        if isinstance(value, types.ModuleType):
            if reaches_capable_module(value.__name__):
                found.setdefault(f"the module {value.__name__}", through)
        elif isinstance(value, (types.FunctionType, type)):
            home = getattr(value, "__module__", None) or ""
            if reaches_capable_module(home):
                found.setdefault(f"{home}.{written}", through)
            else:
                todo.append((value, f"{home}.{getattr(value, '__qualname__', written)}"))

    while todo:
        value, through = todo.pop()
        for code, names in _codes_of(value, seen):
            for inner in _inner_codes(code):
                steps = list(dis.get_instructions(inner))
                for index, step in enumerate(steps):
                    written = step.argval
                    if not isinstance(written, str):
                        continue
                    if step.opname == "IMPORT_NAME":
                        if reaches_capable_module(written):
                            found.setdefault(f"imports {written}", through)
                    elif step.opname in ("LOAD_GLOBAL", "LOAD_NAME"):
                        if written not in names:
                            if written in RUNNING_BUILT_INS:
                                found.setdefault(f"the built-in {written}", through)
                            continue
                        held = names[written]
                        after = steps[index + 1] if index + 1 < len(steps) else None
                        if (
                            isinstance(held, types.ModuleType)
                            and not reaches_capable_module(held.__name__)
                            and after is not None
                            and after.opname == "LOAD_ATTR"
                            and isinstance(after.argval, str)
                        ):
                            judge(getattr(held, after.argval, None), after.argval, through)
                        elif isinstance(held, (list, tuple)):
                            for item in held[:64]:
                                judge(item, written, through)
                        elif isinstance(held, dict):
                            for item in list(held.values())[:64]:
                                judge(item, written, through)
                        else:
                            judge(held, written, through)
                    elif step.opname == "LOAD_ATTR":
                        if PROCESS_ATTRIBUTES.match(written) or REACH_ATTRIBUTES.match(written):
                            found.setdefault(f"the attribute {written}", through)
    return found


@functools.cache
def capable_holders() -> dict[str, tuple[str, ...]]:
    """The harmless modules whose own source imports a module of ``REACH_MODULES`` anywhere
    (at the top or inside a function), names a built-in of ``RUNNING_BUILT_INS``, or holds
    such a module as an attribute: module -> what was found. A module without Python
    source (``sys``, ``time``, ``math``) is not read and is not in the result."""
    holders: dict[str, tuple[str, ...]] = {}
    for module in sorted(HARMLESS_MODULES):
        loaded = importlib.import_module(module)
        found: set[str] = set()
        source = getattr(loaded, "__file__", None)
        if isinstance(source, str) and source.endswith(".py"):
            for node in ast.walk(ast.parse(Path(source).read_text(encoding="utf-8"))):
                if isinstance(node, ast.Import):
                    found.update(
                        alias.name for alias in node.names if reaches_capable_module(alias.name)
                    )
                elif isinstance(node, ast.ImportFrom):
                    if node.level == 0 and node.module and reaches_capable_module(node.module):
                        found.add(node.module)
                elif isinstance(node, ast.Name) and node.id in RUNNING_BUILT_INS:
                    found.add(f"the built-in {node.id}")
        for value in list(vars(loaded).values()):
            if isinstance(value, types.ModuleType) and reaches_capable_module(value.__name__):
                found.add(value.__name__)
        if found:
            holders[module] = tuple(sorted(found))
    return holders


def request_sites(tree: ast.AST) -> list[tuple[str, str, str]]:
    """``(code, called name, method as written)`` for every call in ``tree`` that hands a
    request to the HTTP transport of the tools: a call of ``request_json`` (the method is
    its second argument) or of a name that ends in ``transport`` (its first). A method
    that is not given by position is the empty text, which no entry of the table has."""
    found: list[tuple[str, str, str]] = []
    for scope, node in scoped(tree):
        if not isinstance(node, ast.Call):
            continue
        called = ast.unparse(node.func)
        last = called.rsplit(".", 1)[-1]
        if last == "request_json":
            position = 1
        elif last.endswith("transport"):
            position = 0
        else:
            continue
        method = node.args[position] if len(node.args) > position else None
        written = "" if method is None else ast.unparse(method).replace('"', "'")
        found.append((scope, called, written))
    return found


def request_site_offences(trees: Mapping[str, ast.Module]) -> list[tuple[str, str, str, str]]:
    """Sorted request sites of ``trees`` that are not in ``REQUEST_SITES``."""
    return sorted(
        {
            (name, *site)
            for name, tree in trees.items()
            for site in request_sites(tree)
            if (name, *site) not in REQUEST_SITES
        }
    )


def dynamic_imports(tree: ast.AST) -> list[ast.Call]:
    calls: list[ast.Call] = []
    for node in walk(tree):
        if not isinstance(node, ast.Call):
            continue
        target = node.func
        called = (
            target.id
            if isinstance(target, ast.Name)
            else target.attr
            if isinstance(target, ast.Attribute)
            else ""
        )
        if called in DYNAMIC_IMPORTERS:
            calls.append(node)
    return calls


def importer_mentions(tree: ast.AST) -> list[str]:
    """Every place where ``tree`` names a function that imports by name in another way
    than calling it under its own name: as a value (``load = importlib.import_module``),
    under an alias (``from importlib import import_module as load``), as a text (the name
    of a lookup) or in a class pattern. A call made through such a name is not seen as an
    import by ``dynamic_imports``, so each of them is refused."""
    parents = parents_of(tree)
    found: list[str] = []
    for node in walk(tree):
        parent = parents.get(id(node))
        if isinstance(node, (ast.Name, ast.Attribute)):
            last = node.id if isinstance(node, ast.Name) else node.attr
            called = isinstance(parent, ast.Call) and parent.func is node
            if last in DYNAMIC_IMPORTERS and not called:
                found.append(f"{ast.unparse(node)} is used as a value")
        elif isinstance(node, ast.alias):
            if node.name in DYNAMIC_IMPORTERS and node.asname not in (None, node.name):
                found.append(f"{node.name} is imported as {node.asname}")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if node.value in DYNAMIC_IMPORTERS:
                found.append(f"{node.value} is named as a text")
        elif isinstance(node, ast.MatchClass):
            found.extend(
                f"{name} is taken by a class pattern"
                for name in node.kwd_attrs
                if name in DYNAMIC_IMPORTERS
            )
    return found


def computed_imports(trees: Mapping[str, ast.Module]) -> list[tuple[str, str]]:
    """Sorted ``(file, what)`` for every import made at run time whose module name is not
    written as fixed text, and for every mention of an importing function through which
    such an import could be made unseen (``importer_mentions``)."""
    found: list[tuple[str, str]] = []
    for name, tree in trees.items():
        for call in dynamic_imports(tree):
            target = call.args[0] if call.args else None
            if not (isinstance(target, ast.Constant) and isinstance(target.value, str)):
                found.append((name, ast.unparse(call)))
        found.extend((name, mention) for mention in importer_mentions(tree))
    return sorted(found)


def fixed_text_of(relative: str, holder: str) -> str | None:
    """The text that the shipped file ``relative`` assigns to the name ``holder``, when
    that name is assigned exactly once in the file, as a text constant, at module level or
    in a class body, and when no shipped Python file writes it as the target of an
    attribute assignment or as a whole text (the name of a ``setattr``). None otherwise.
    A new value given at run time by code that is not read is not seen."""
    targets = [
        node
        for node in walk(tree_of(relative))
        if isinstance(node, ast.Name)
        and node.id == holder
        and isinstance(node.ctx, (ast.Store, ast.Del))
    ]
    values = [
        node.value
        for scope, node in scoped(tree_of(relative))
        if isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id == holder
        and "." not in scope.replace(MODULE, "")
    ]
    elsewhere = [
        name
        for name, tree in python_trees().items()
        for node in walk(tree)
        if (
            isinstance(node, ast.Attribute)
            and node.attr == holder
            and isinstance(node.ctx, (ast.Store, ast.Del))
        )
        or (isinstance(node, ast.Constant) and node.value == holder)
    ]
    if len(targets) != 1 or len(values) != 1 or elsewhere:
        return None
    value = values[0]
    return value.value if isinstance(value, ast.Constant) and isinstance(value.value, str) else None


def is_mail_module(module: str) -> bool:
    return module.split(".")[0] in MAIL_MODULES


def mail_imports(trees: Mapping[str, ast.Module]) -> list[tuple[str, str]]:
    """``(file, module)`` for every import of a mail module, written as a statement or as
    the fixed name of an import made at run time."""
    found: list[tuple[str, str]] = []
    for name, tree in trees.items():
        found.extend((name, module) for module in static_imports(tree) if is_mail_module(module))
        for call in dynamic_imports(tree):
            target = call.args[0] if call.args else None
            if (
                isinstance(target, ast.Constant)
                and isinstance(target.value, str)
                and is_mail_module(target.value)
            ):
                found.append((name, target.value))
    return found


@functools.cache
def first_party_packages() -> frozenset[str]:
    packages = {"a3_assistant", "a3_memory"}
    for path in (ROOT / "src").iterdir():
        if (path / "__init__.py").is_file():
            packages.add(path.name)
    return frozenset(packages)


def functions_of(tree: ast.Module) -> dict[str, ast.FunctionDef]:
    return {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}


def methods_of(tree: ast.Module, class_name: str) -> dict[str, ast.FunctionDef]:
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            return {item.name: item for item in node.body if isinstance(item, ast.FunctionDef)}
    raise AssertionError(f"class {class_name} is not defined")


def closure(start: str, graph: Mapping[str, set[str]]) -> set[str]:
    """Everything reachable from ``start`` in ``graph``, ``start`` included."""
    seen = {start}
    pending = [start]
    while pending:
        for name in graph.get(pending.pop(), set()):
            if name not in seen:
                seen.add(name)
                pending.append(name)
    return seen


def self_attribute(node: ast.AST) -> str | None:
    """``name`` when ``node`` is ``self.name``."""
    if (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "self"
    ):
        return node.attr
    return None


def broker_call_graph() -> tuple[dict[str, str], dict[str, set[str]]]:
    """The dispatch table (operation -> method) and, per method of ``Broker``, the other
    methods it refers to through ``self``. A reference counts whether it is called or not."""
    methods = methods_of(tree_of(BROKER_SERVICE), "Broker")
    graph = {
        name: {
            attribute
            for node in walk(method)
            if (attribute := self_attribute(node)) in methods and attribute != name
        }
        for name, method in methods.items()
    }
    tables = [
        node
        for node in walk(methods["__init__"])
        if isinstance(node, (ast.Assign, ast.AnnAssign))
        and any(
            self_attribute(target) == "_ops"
            for target in (node.targets if isinstance(node, ast.Assign) else [node.target])
        )
    ]
    assert len(tables) == 1, "the dispatch table must be assigned exactly once"
    table = tables[0].value
    assert isinstance(table, ast.Dict)
    operations: dict[str, str] = {}
    for key, value in zip(table.keys, table.values, strict=True):
        assert isinstance(key, ast.Constant) and isinstance(key.value, str)
        handler = self_attribute(value)
        assert handler in methods, ast.unparse(value)
        operations[key.value] = handler
    return operations, graph


# --- Detectors: text rules and hosts ------------------------------------------------------


@dataclass(frozen=True)
class TextRule:
    """A pattern that may be written only in the named files.

    ``in_tests`` is None when the rule does not apply to files under ``tests/``, else the
    test files that may hold the pattern.
    """

    name: str
    pattern: re.Pattern[str]
    allowed: frozenset[str]
    in_tests: frozenset[str] | None = None
    # Lower-case pieces of which a match holds at least one. When given, a text without
    # any of them is not searched: the pattern is slow on large files.
    pieces: tuple[str, ...] = ()


TEXT_RULES: tuple[TextRule, ...] = (
    TextRule("gmail send endpoint", SEND_ENDPOINT, frozenset({BROKER_GOOGLE})),
    TextRule("mail protocol or mail program", MAIL_WORD, BASELINE_FILES),
    # No developer tool is excused: a deliver option followed by a target that is not mail
    # is not a match of the pattern, in a shell line or in an argument list.
    TextRule("mail sender of Hermes", HERMES_MAIL_SENDER, BASELINE_FILES),
    TextRule(
        "mail delivery provider",
        MAIL_PROVIDER,
        BASELINE_FILES,
        TESTS_NAMING_MAIL_PROVIDERS,
        (*MAIL_PROVIDER_HOSTS, *MAIL_PROVIDER_WORDS, "amazonaws.com"),
    ),
    # The live gate runner counts the operations of its run by name, both send-capable
    # ones among them; ``DeveloperToolTests`` pins how it writes them (as keys that are
    # read; the loop name that goes through them is followed) and that it holds no
    # broker call.
    TextRule(
        "second send operation",
        re.compile(r"send\.execute"),
        frozenset({BROKER_SERVICE}) | SEND_OPERATION_NAMERS,
    ),
)


def judged_text(name: str, text: str) -> str:
    """``text`` as the word rules read it: a Hermes configuration file without the list
    items that name a skill the baseline disables."""
    if name.startswith(HERMES_CONFIG_DIR) and name.endswith((".yaml", ".yml")):
        return DISABLED_SKILL_ITEM.sub("", text)
    return text


def text_offences(
    texts: Mapping[str, str], rules: tuple[TextRule, ...] = TEXT_RULES
) -> list[tuple[str, str]]:
    """Sorted ``(rule, file)`` for every file that holds a pattern it may not hold."""
    offences: list[tuple[str, str]] = []
    judged = {name: judged_text(name, text) for name, text in texts.items()}
    for rule in rules:
        for name, text in judged.items():
            allowed = rule.in_tests if is_test(name) else rule.allowed
            if allowed is None or name in allowed:
                continue
            if rule.pieces:
                lowered = text.lower()
                if not any(piece in lowered for piece in rule.pieces):
                    continue
            if rule.pattern.search(text):
                offences.append((rule.name, name))
    return sorted(offences)


def url_hosts(tree: ast.AST) -> set[str]:
    """The hosts of every address with a scheme in a text constant of ``tree``, lower-cased."""
    return {host.lower() for text in strings(tree) for host in URL_HOST.findall(text)}


def bare_hosts(tree: ast.AST) -> set[str]:
    """Every text constant of ``tree`` that is a host as a whole (``BARE_HOST``), without
    its port and path, lower-cased. Broker operation names and the texts of ``NOT_HOSTS``
    have that shape and are left out."""
    found: set[str] = set()
    for text in strings(tree):
        if text in OPS or text in NOT_HOSTS:
            continue
        match = BARE_HOST.match(text.strip())
        if match is not None:
            found.add(match.group(1).lower())
    return found


def written_hosts(tree: ast.AST) -> set[str]:
    """Every host ``tree`` writes: after a scheme, or as a text that is a host as a whole."""
    return url_hosts(tree) | bare_hosts(tree)


def host_offences(trees: Mapping[str, ast.Module]) -> list[tuple[str, str]]:
    """Sorted ``(file, host)`` for every written host that is not in ``KNOWN_HOSTS``."""
    return sorted(
        (name, host)
        for name, tree in trees.items()
        for host in written_hosts(tree)
        if host not in KNOWN_HOSTS
    )


def is_configuration_text(name: str) -> bool:
    """True for a shipped file that is neither Python, nor a document, nor a test."""
    return not (name.endswith(".py") or name.endswith(DOCUMENT_SUFFIXES) or is_test(name))


def config_host_offences(texts: Mapping[str, str]) -> list[tuple[str, str]]:
    """Sorted ``(file, host)`` for every host written after a scheme in a shipped file that
    is neither Python nor a document (a shell script, a service definition, a
    configuration, a template) and that is in neither host table."""
    return sorted(
        {
            (name, host.lower())
            for name, text in texts.items()
            if is_configuration_text(name)
            for host in URL_HOST.findall(text)
            if host.lower() not in KNOWN_HOSTS and host.lower() not in CONFIG_FILE_HOSTS
        }
    )


# --- 1. Repository scan -------------------------------------------------------------------


class RepositoryScanTests(unittest.TestCase):
    """T-SEC-18 (M4): one file in the repository can deliver mail, by one call."""

    def test_the_scan_reads_every_tracked_text_file_outside_the_planning_package(self) -> None:
        repo = repository()
        self.assertIn(repo.source, ("git", "walk"))
        read = set(repo.texts)
        # Root-level files, every source directory, and files that are not Python.
        for relative in (
            "README.md",
            "AGENTS.md",
            "pyproject.toml",
            ".gitignore",
            BROKER_GOOGLE,
            BROKER_SERVICE,
            MAIL_CLIENT,
            SEND_TOOLS,
            PLUGIN_ENTRY,
            "a3_assistant/plugin.yaml",
            "deploy/hermes/security-baseline.yaml",
            "scripts/workflow.py",
            "tests/security/harness.py",
        ):
            self.assertIn(relative, read)
        for prefix in ("src/a3_router/", "src/a3_operator/", "skills/", "laptop/", TESTS_PREFIX):
            self.assertTrue(any(name.startswith(prefix) for name in read), prefix)
        self.assertGreater(len(python_trees()), 30)
        self.assertGreater(len(trees_of_tests()), 20)
        # Nothing of the excluded places was read.
        for name in read:
            parts = name.split("/")
            self.assertNotEqual(parts[0], "planning", name)
            self.assertEqual({".artifacts", ".venv", ".git"} & set(parts), set(), name)
            self.assertFalse(name.endswith(".lock"), name)
        # A file that is not text may only be an image or a document.
        strange = [name for name in repo.opaque if Path(name).suffix.lower() not in BINARY_SUFFIXES]
        self.assertEqual(strange, [])
        if repo.source == "git":
            # The walk used in a copy without Git must find every file Git lists, or a
            # send path could pass there unseen. A new hidden file belongs in
            # WALK_HIDDEN_FILES.
            walked = set(walk_files(ROOT))
            listed = {name for name in (git_files(ROOT) or []) if (ROOT / name).is_file()}
            self.assertEqual(sorted(name for name in listed - walked if kept(name)), [])

    def test_a_copy_without_git_is_walked_and_no_secret_file_is_opened(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a3-scan-walk-") as folder:
            root = Path(folder)
            files: dict[str, bytes] = {
                "README.md": b"text\n",
                "notify.sh": b"#!/bin/sh\nmsmtp someone\n",
                ".env.example": b"A3_BROKER_KEY=\n",
                ".env": b"never read\n",
                ".env.local": b"never read\n",
                ".netrc": b"never read\n",
                "auth.json": b"{}\n",
                "google_token.json": b"{}\n",
                "client_secret_1.json": b"{}\n",
                "identity.pem": b"never read\n",
                "uv.lock": b"lock\n",
                "deploy/hermes/start.sh": b"hermes send --to someone\n",
                "deploy/hermes/other.lock": b"lock\n",
                "src/pkg/module.py": b"VALUE = 1\n",
                "src/pkg/__pycache__/module.cpython-313.pyc": b"\0\0",
                "planning/evidence/report.md": b"smtp\n",
                ".artifacts/hermes/tool.py": b"import smtplib\n",
                ".venv/lib/site.py": b"import smtplib\n",
                ".hidden/tool.py": b"import smtplib\n",
                "build/copy.py": b"import smtplib\n",
                "node_modules/pkg/index.js": b"smtp\n",
                "docs/picture.png": b"\x89PNG\0\0",
                "docs/blob.bin": b"\0\1\2",
                "docs/latin.txt": b"caf\xe9\n",
            }
            for relative, data in files.items():
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            with mock.patch.object(subprocess, "run", side_effect=FileNotFoundError("git")):
                names, source = listed_files(root)
            self.assertEqual(source, "walk")
            self.assertEqual(
                names,
                [
                    ".env.example",
                    "README.md",
                    "deploy/hermes/start.sh",
                    "docs/blob.bin",
                    "docs/latin.txt",
                    "docs/picture.png",
                    "notify.sh",
                    "src/pkg/module.py",
                ],
            )
            texts, opaque = read_texts(root, names)
            self.assertEqual(opaque, ["docs/blob.bin", "docs/latin.txt", "docs/picture.png"])
            self.assertEqual(
                sorted(texts),
                [
                    ".env.example",
                    "README.md",
                    "deploy/hermes/start.sh",
                    "notify.sh",
                    "src/pkg/module.py",
                ],
            )
            # A failing Git, and a Git that tracks nothing here, fall back as well.
            failed = subprocess.CompletedProcess(["git"], 128, b"", b"not a repository")
            with mock.patch.object(subprocess, "run", return_value=failed):
                self.assertEqual(listed_files(root), (names, "walk"))
            empty = subprocess.CompletedProcess(["git"], 0, b"", b"")
            with mock.patch.object(subprocess, "run", return_value=empty):
                self.assertEqual(listed_files(root), (names, "walk"))
            # With Git, its list is used as it is, minus the excluded places.
            listing = b"README.md\0planning/x.md\0uv.lock\0.venv/a.py\0src/pkg/module.py\0"
            tracked = subprocess.CompletedProcess(["git"], 0, listing, b"")
            with mock.patch.object(subprocess, "run", return_value=tracked) as run:
                self.assertEqual(listed_files(root), (["README.md", "src/pkg/module.py"], "git"))
            for call in run.call_args_list:
                command = call.args[0]
                self.assertEqual(command[:5], ["git", "-C", str(root), "ls-files", "-z"])

    def test_no_file_breaks_a_text_rule(self) -> None:
        """The deny lists over every text file read: the send endpoint, mail protocols and
        programs, the mail sender of Hermes, mail delivery providers, ``send.execute``."""
        self.assertEqual(text_offences(repository().texts), [])
        # The rules that allow a file do find their pattern there: the lists are not empty
        # by accident.
        texts = repository().texts
        self.assertIsNotNone(SEND_ENDPOINT.search(texts[BROKER_GOOGLE]))
        self.assertIsNotNone(MAIL_WORD.search(texts["a3_assistant/hermes_config.py"]))
        self.assertIsNotNone(HERMES_MAIL_SENDER.search(texts["a3_assistant/hermes_config.py"]))
        self.assertIn("send.execute", texts[BROKER_SERVICE])

    def test_the_gmail_send_endpoint_is_written_in_exactly_one_file(self) -> None:
        holders = [name for name, text in text_files().items() if SEND_ENDPOINT.search(text)]
        self.assertEqual(holders, [BROKER_GOOGLE])
        in_code = {
            name: [text for text in strings(tree) if SEND_ENDPOINT.search(text)]
            for name, tree in python_trees().items()
        }
        self.assertEqual(
            {name: found for name, found in in_code.items() if found},
            {BROKER_GOOGLE: ["/users/me/messages/send"]},
        )
        # That one text is the tail of the module-level send address and nothing else.
        assigned = [
            node
            for node in tree_of(BROKER_GOOGLE).body
            if isinstance(node, ast.Assign) and SEND_ENDPOINT.search(ast.unparse(node.value))
        ]
        self.assertEqual(len(assigned), 1)
        self.assertEqual(
            ast.unparse(assigned[0]).replace('"', "'"),
            f"{SEND_URL_NAME} = f'{{{GMAIL_BASE_NAME}}}/users/me/messages/send'",
        )

    def test_every_google_address_is_one_of_three_constants(self) -> None:
        """The three constants of the mail and calendar path (Gmail, Calendar, the token
        refresh) and, since M5, a fourth address that is no part of it: the Cloud Storage
        endpoint of the state sync, written in its settings file and nowhere else."""
        found = {
            name: sorted({text for text in strings(tree) if GOOGLE_HOST in text})
            for name, tree in service_trees().items()
        }
        self.assertEqual(
            {name: hosts for name, hosts in found.items() if hosts},
            {
                MAIL_CLIENT: [
                    "https://gmail.googleapis.com/gmail/v1",
                    "https://www.googleapis.com/calendar/v3",
                ],
                BROKER_GOOGLE: ["https://oauth2.googleapis.com/token"],
                STATE_CONFIG: ["https://storage.googleapis.com"],
                # M7: the defaults of the supervisor's read-only endpoints.
                "src/a3_supervisor/config.py": [
                    "https://secretmanager.googleapis.com",
                    "https://storage.googleapis.com",
                ],
            },
        )
        # The state sync and the memory plugin name no Gmail address and no mail host.
        for name, tree in service_trees().items():
            if name.startswith((STATE_PREFIX, MEMORY_PREFIX)):
                hosts = written_hosts(tree) - {"127.0.0.1", "localhost"}
                self.assertEqual(hosts, STATE_HOSTS if name == STATE_CONFIG else set(), name)

    def test_every_host_written_in_the_code_is_a_known_host(self) -> None:
        """A second way out over HTTP needs an address. Every host that service code writes
        out, after a scheme or as a text of its own, is in the table, so a new one (a mail
        API or anything else) fails here."""
        self.assertEqual(host_offences(service_trees()), [])
        used = {host for tree in service_trees().values() for host in written_hosts(tree)}
        for host in ("gmail.googleapis.com", "www.googleapis.com", "oauth2.googleapis.com"):
            self.assertIn(host, used)
        # The loopback address is written bare (a bind address, a default), so the rule
        # for bare hosts is not an empty one on this tree.
        bare = {host for tree in service_trees().values() for host in bare_hosts(tree)}
        self.assertIn("127.0.0.1", bare)
        self.assertLessEqual(bare, set(KNOWN_HOSTS))
        tool_hosts = [item for hosts in TOOL_HOSTS.values() for item in hosts.items()]
        for host, reason in (*KNOWN_HOSTS.items(), *tool_hosts, *CONFIG_FILE_HOSTS.items()):
            self.assertTrue(reason)
            self.assertIsNone(MAIL_PROVIDER.search(host), host)
        # A text that is excused from the rule is excused for a stated reason, is used,
        # and is no host of the table.
        shaped = {
            text
            for tree in service_trees().values()
            for text in strings(tree)
            if BARE_HOST.match(text)
        }
        for text, reason in NOT_HOSTS.items():
            with self.subTest(text=text):
                self.assertTrue(reason)
                self.assertIsNotNone(BARE_HOST.match(text))
                self.assertNotIn(text, KNOWN_HOSTS)
                self.assertIn(text, shaped)
        for operation in OPS:
            self.assertNotIn(operation, KNOWN_HOSTS)
        self.assertLessEqual(shaped, set(KNOWN_HOSTS) | set(NOT_HOSTS) | set(OPS))

    def test_every_host_in_a_shipped_configuration_or_script_is_a_known_host(self) -> None:
        """Shell scripts, service definitions, templates and configuration files are no
        Python: their hosts are read as text, after a scheme."""
        self.assertEqual(config_host_offences(text_files()), [])
        judged = [name for name in text_files() if is_configuration_text(name)]
        for relative in (".env.example", "pyproject.toml", "a3_assistant/plugin.yaml"):
            self.assertIn(relative, judged)
        self.assertNotIn("README.md", judged)

    def test_service_code_imports_only_listed_modules(self) -> None:
        """Allow list, not deny list: a service file imports or reaches first-party code,
        a module of the harmless list, or a module listed for that very file with a
        reason. A file that newly imports a module able to open a connection, or reaches
        one through a name it already has, fails here."""
        self.assertEqual(import_offences(service_trees()), [])
        # No name of a service file stands for more than one module, so every use of a
        # name is judged against the one module the file binds it to.
        # The one name that is listed: two functions of the state sync command each bind
        # the local name ``module``, to one first-party module each, by a fixed name, and
        # take three functions of those two modules from it.
        names_reader = ModuleReader()
        for relative in service_trees():
            names = names_reader.names(relative)
            if relative != STATE_MAIN:
                self.assertEqual(names.several(), [], relative)
                continue
            self.assertEqual(names.several(), ["module"])
            self.assertEqual(names.all_of("module"), ("a3_state.registration", "a3_state.seed"))
        taken_of_module = {
            node.attr
            for node in walk(tree_of(STATE_MAIN))
            if isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "module"
        }
        self.assertEqual(
            taken_of_module, {"default_profile_dir", "seed_profile", "register_default_jobs"}
        )
        # The other computed use that is listed: the deadline tools enter the skill script
        # in the module table and take it out again, under one private name, and read
        # nothing from the table.
        computed_entries = {
            (relative, module)
            for relative, modules in CAPABLE_MODULES.items()
            for module in modules
            if module.startswith(COMPUTED_USE)
        }
        deadline = "a3_assistant/deadline_tools.py"
        self.assertEqual(
            computed_entries,
            {
                (deadline, COMPUTED_USE + SYSTEM_MODULE_TABLE),
                (STATE_MAIN, COMPUTED_USE + "the name module stands for more than one module"),
            },
        )
        parents = parents_of(tree_of(deadline))
        table_uses = sorted(
            ast.unparse(parents[id(node)])
            for node in walk(tree_of(deadline))
            if isinstance(node, ast.Attribute)
            and node.attr == "modules"
            and isinstance(node.value, ast.Name)
            and node.value.id == "sys"
        )
        self.assertEqual(table_uses, ["sys.modules.pop", "sys.modules[_MODULE_NAME]"])
        stores = [
            node
            for node in walk(tree_of(deadline))
            if isinstance(node, ast.Subscript) and ast.unparse(node) == "sys.modules[_MODULE_NAME]"
        ]
        self.assertEqual([type(node.ctx).__name__ for node in stores], ["Store"])
        self.assertEqual(files_mentioning("modules", service_trees()), [deadline])
        # A file that is listed for ``importlib`` takes the listed loaders of it only.
        self.assertEqual(importlib_use_offences(service_trees()), [])
        self.assertEqual(
            set(IMPORTLIB_USES),
            {
                relative
                for relative, modules in CAPABLE_MODULES.items()
                if any(module.split(".")[0] == "importlib" for module in modules)
            },
        )
        reader = ModuleReader()
        for relative, allowed in IMPORTLIB_USES.items():
            taken = {
                f"{module}.{name}"
                for module, name, _ in reader.attribute_uses(tree_of(relative), relative)
                if module is not None and module.split(".")[0] == "importlib"
            }
            self.assertEqual(taken, set(allowed), relative)
        # The reader is not an empty rule on this tree: it finds the network module of
        # the shared transport through the attribute chain alone.
        reached, _ = ModuleReader().reached(
            tree_of("a3_assistant/common.py"), "a3_assistant/common.py"
        )
        self.assertIn("urllib.request", reached)
        for relative, modules in CAPABLE_MODULES.items():
            self.assertNotIn(relative, DEVELOPER_TOOLS)
            for module, reason in modules.items():
                with self.subTest(file=relative, module=module):
                    self.assertTrue(reason)
                    self.assertNotIn(module, HARMLESS_MODULES)
                    self.assertFalse(is_mail_module(module))
        # No harmless module is a mail module, a process module or one that opens a
        # connection or finds an object by a dotted path.
        refused = {
            *MAIL_MODULES,
            *PROCESS_MODULES,
            *OUTBOUND_MODULES,
            "http",
            "http.server",
            "urllib",
            "email",
            "importlib",
            "importlib.util",
            "pkgutil",
            "pydoc",
            "operator",
            "inspect",
            "gc",
            "ctypes",
            "asyncio",
            "socketserver",
            "ftplib",
            "telnetlib",
            "xmlrpc",
            "logging.handlers",
            "logging.config",
            "runpy",
            "code",
            "pickle",
        }
        self.assertEqual(HARMLESS_MODULES & refused, set())
        self.assertLessEqual(
            HARMLESS_MODULES,
            set(sys.stdlib_module_names) | {name for name in HARMLESS_MODULES if "." in name},
        )
        for module in HARMLESS_MODULES:
            self.assertIn(module.split(".")[0], sys.stdlib_module_names)
        # The files that hold a module able to reach another host, by name.
        outbound = {
            relative
            for relative, tree in service_trees().items()
            if OUTBOUND_MODULES & set(imported_modules(tree, relative))
        }
        self.assertLessEqual(
            outbound,
            {
                "a3_assistant/common.py",
                BROKER_CLIENT,
                "a3_assistant/source_report.py",
                "src/a3_operator/run_now.py",
                "src/a3_operator/server.py",
                "src/a3_router/upstreams.py",
                # M5: the Cloud Storage client, and the marker service on a Unix socket.
                STATE_BUCKET,
                STATE_SERVICE,
                # M7: the supervisor's read-only Google calls, its loopback and Unix
                # socket probes, and the web UI's forwards to loopback.
                "src/a3_supervisor/gcp.py",
                "src/a3_supervisor/supervisor.py",
                "src/a3_supervisor/tailnet.py",
                "src/a3_web/server.py",
            },
        )
        self.assertIn("a3_assistant/common.py", outbound)
        # Of the state sync, the bucket client is the one file that holds a module which
        # opens a network connection; the marker service makes Unix sockets and names no
        # other address family, and no other file of the package or of the memory plugin
        # holds such a module.
        self.assertEqual(
            {name for name in outbound if name.startswith((STATE_PREFIX, MEMORY_PREFIX))},
            {STATE_BUCKET, STATE_SERVICE},
        )
        families = {
            node.attr
            for node in walk(tree_of(STATE_SERVICE))
            if isinstance(node, ast.Attribute) and node.attr.startswith("AF_")
        }
        self.assertEqual(families, {"AF_UNIX"})
        made = [
            ast.unparse(node)
            for node in walk(tree_of(STATE_SERVICE))
            if isinstance(node, ast.Call) and ast.unparse(node.func).startswith("socket.")
        ]
        self.assertEqual(set(made), {"socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)"})
        # The mail tools, the send module, the guard and the broker service hold none.
        for relative in ("a3_assistant/email_tools.py", SEND_TOOLS, BROKER_SERVICE, MAIL_CLIENT):
            self.assertIn(relative, service_trees())
            self.assertNotIn(relative, outbound)

    def test_the_capable_attributes_of_the_harmless_modules_are_the_known_ones(self) -> None:
        """The harmless list rests on this: every attribute of a harmless module that
        ``capability_of`` refuses is a program starter by name, an entry of the table, the
        same object as one of those under another module, or the import record of the
        module. Each module of the list is loaded and every name of it is judged."""
        aliases = {("collections.abc", "FunctionType")}
        records = {"__loader__", "__spec__"}
        found: dict[tuple[str, str], str] = {}
        for module in sorted(HARMLESS_MODULES):
            for name in dir(importlib.import_module(module)):
                what = capability_of(module, name)
                if what is not None:
                    found[module, name] = what
        self.assertLessEqual(records, REFLECTION_ATTRIBUTES)
        for (module, name), what in sorted(found.items()):
            with self.subTest(module=module, name=name):
                if PROCESS_ATTRIBUTES.match(name):
                    self.assertEqual(what, STARTS_A_PROGRAM)
                    self.assertIn(module, ("os", "sys"))
                elif name in records:
                    self.assertTrue(what.startswith("is defined in _frozen_importlib"))
                elif (module, name) in aliases:
                    self.assertEqual(what, RUNS_TEXT)
                else:
                    self.assertEqual(CAPABLE_ATTRIBUTES.get((module, name)), what)
        self.assertLessEqual(aliases, set(found))
        # The starters every platform has are among them, and so is each table entry that
        # this Python has.
        for name in ("system", "popen", "execv", "execve", "spawnv", "_execvpe"):
            self.assertEqual(found.get(("os", name)), STARTS_A_PROGRAM, name)
        if hasattr(os, "fork"):
            for name in ("fork", "forkpty", "posix_spawn", "posix_spawnp"):
                self.assertEqual(found.get(("os", name)), STARTS_A_PROGRAM, name)
        for (module, name), what in CAPABLE_ATTRIBUTES.items():
            self.assertIn(module, HARMLESS_MODULES)
            if hasattr(importlib.import_module(module), name):
                self.assertEqual(found.get((module, name)), what)
        for name in ("meta_path", "path_hooks", "_getframe", "settrace"):
            self.assertTrue(hasattr(sys, name), name)
        # A name is matched as a whole: these are not starters.
        for name in ("register_at_fork", "get_exec_path", "executable", "O_CLOEXEC", "systems"):
            self.assertIsNone(PROCESS_ATTRIBUTES.match(name), name)
        # A module outside the harmless list is judged as a module, not by attribute.
        self.assertIsNone(capability_of("urllib.request", "urlopen"))
        self.assertIsNone(capability_of(None, "urlopen"))
        self.assertEqual(capability_of(None, "popen"), STARTS_A_PROGRAM)
        self.assertEqual(capability_of("subprocess", "popen"), STARTS_A_PROGRAM)

    def test_service_code_takes_only_listed_attributes_of_library_modules(self) -> None:
        """Allow list of attributes: every attribute service code takes by a fixed name from
        a module that is not first-party is in ``LIBRARY_USES``, and the table holds exactly
        what is used, so that a new attribute fails here until it is looked at. No private
        name of a library module is taken. The deny tables are not what this rests on."""
        trees = service_trees()
        self.assertEqual(library_use_offences(trees), [])
        used: dict[str, set[str]] = {}
        for module, attribute in library_uses(trees):
            used.setdefault(module, set()).add(attribute)
        self.assertEqual(
            {module: frozenset(attributes) for module, attributes in used.items()}, LIBRARY_USES
        )
        self.assertGreater(sum(len(attributes) for attributes in LIBRARY_USES.values()), 100)
        listed = {module for modules in CAPABLE_MODULES.values() for module in modules}
        for module, attributes in sorted(LIBRARY_USES.items()):
            for attribute in sorted(attributes):
                with self.subTest(module=module, attribute=attribute):
                    self.assertFalse(attribute.startswith("_"))
                    if module not in HARMLESS_MODULES:
                        # A module of the per-file list, or the package that holds one.
                        self.assertTrue(
                            any(name == module or name.startswith(f"{module}.") for name in listed)
                        )
                        continue
                    # No listed attribute of a harmless module is one the deny tables
                    # refuse, and the code of each was read: what it names is either
                    # nothing or reviewed with a reason.
                    self.assertIsNone(capability_of(module, attribute))
                    found = code_reach(module, attribute)
                    if found:
                        self.assertIn((module, attribute), REVIEWED_REACH, found)
        self.assertLessEqual(set(REVIEWED_REACH_SINCE), set(REVIEWED_REACH))
        for (module, attribute), reason in REVIEWED_REACH.items():
            self.assertIn(module, HARMLESS_MODULES)
            self.assertIn(attribute, LIBRARY_USES[module])
            self.assertTrue(reason)
            if sys.version_info[:2] >= REVIEWED_REACH_SINCE.get((module, attribute), (0, 0)):
                self.assertTrue(code_reach(module, attribute), (module, attribute))
        # ``os.kill`` is in the table for one call, which asks whether a process exists:
        # the signal is written as 0 in the call.
        kills = [
            (relative, ast.unparse(node))
            for relative, tree in trees.items()
            for node in walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "kill"
        ]
        self.assertEqual(kills, [(STATE_RESTORE, "os.kill(pid, 0)")])
        self.assertEqual(files_mentioning("kill", trees), [STATE_RESTORE])
        for relative, private in PRIVATE_USES.items():
            self.assertIn(relative, trees)
            for dotted, reason in private.items():
                module, _, attribute = dotted.rpartition(".")
                self.assertTrue(attribute.startswith("_") and reason, dotted)
                self.assertIn(relative, library_uses(trees).get((module, attribute), set()))
        # Which harmless modules hold a module that starts programs, opens connections or
        # loads code is computed from their source, not taken from a table. For each of
        # them the attributes in use are pinned exactly.
        holders = capable_holders()
        self.assertIn("subprocess", holders["uuid"])
        self.assertIn("socket", holders["uuid"])
        self.assertIn("subprocess", holders["os"])
        self.assertLessEqual(set(holders), HARMLESS_MODULES)
        for module in holders:
            with self.subTest(holder=module):
                self.assertEqual(
                    frozenset(used.get(module, ())), LIBRARY_USES.get(module, frozenset())
                )
        # The reading of the code is not an empty rule: it finds the starter that the deny
        # tables missed and its public callers, and finds nothing in the one attribute of
        # that module that is in use. Code written in C is not read.
        for name in ("_get_command_stdout", "getnode", "uuid1"):
            self.assertIn("imports subprocess", code_reach("uuid", name), name)
        self.assertIn("the attribute Popen", code_reach("os", "popen"))
        self.assertIn("the built-in exec", code_reach("dataclasses", "dataclass"))
        self.assertEqual(code_reach("uuid", "uuid4"), {})
        self.assertEqual(code_reach("os", "system"), {})
        self.assertEqual(LIBRARY_USES["uuid"], frozenset({"uuid4"}))

    def test_every_lookup_by_a_computed_name_is_a_listed_one(self) -> None:
        """``getattr(thing, name)`` takes whatever name it is given from whatever it is
        given. Service code writes two such calls, one on the guard object over a fixed
        tuple and one on a module of Hermes with a name held in a constant, and names the
        three built-ins that take a name nowhere but as the function of a call."""
        trees = service_trees()
        self.assertEqual(lookup_offences(trees), [])
        self.assertEqual(set(COMPUTED_LOOKUPS), {"a3_assistant/guard.py", MEMORY_HOOKS})
        for relative, calls in COMPUTED_LOOKUPS.items():
            self.assertEqual(sorted(computed_lookups(trees[relative])), sorted(calls))
            self.assertTrue(all(calls.values()))
        every = [call for tree in trees.values() for call in computed_lookups(tree)]
        scanner_call = "getattr(importlib.import_module(SCANNER_MODULE), SCANNER_FUNCTION, None)"
        self.assertEqual(sorted(every), sorted(["getattr(guard, name)", scanner_call]))
        # The name the second call takes is assigned once, as fixed text, and is written
        # nowhere else as a target or as a text.
        self.assertEqual(fixed_text_of(MEMORY_HOOKS, "SCANNER_FUNCTION"), "scan_for_threats")
        # None of the six lookup built-ins has another meaning in a service file, and the
        # three that take a name are written as the function of a call and nowhere else, so
        # that the calls counted above are the calls there are, as far as names are fixed.
        self.assertEqual(
            LOOKUP_BUILT_INS, {"getattr", "setattr", "delattr", "hasattr", "vars", "dir"}
        )
        for relative, tree in trees.items():
            with self.subTest(file=relative):
                self.assertEqual(lookup_bindings(tree), [])
                self.assertEqual(lookup_mentions(tree), [])
                self.assertEqual(ModuleReader().rebound(tree, relative), frozenset())
        # What the listed call goes over is a tuple of fixed texts in the same file.
        guard = trees["a3_assistant/guard.py"]
        loops = [
            node
            for node in walk(guard)
            if isinstance(node, ast.For)
            and any(ast.unparse(inner) == "getattr(guard, name)" for inner in ast.walk(node))
        ]
        self.assertEqual([ast.unparse(node.iter) for node in loops], ["HOOK_NAMES"])
        self.assertEqual([ast.unparse(node.target) for node in loops], ["name"])
        names = [
            node.value
            for node in guard.body
            if isinstance(node, ast.AnnAssign) and ast.unparse(node.target) == "HOOK_NAMES"
        ]
        self.assertEqual(len(names), 1)
        value = names[0]
        assert isinstance(value, ast.Tuple)
        for element in value.elts:
            self.assertIsInstance(element, ast.Constant)
            assert isinstance(element, ast.Constant)
            self.assertRegex(str(element.value), r"\A[a-z][a-z_]*\Z")

    def test_every_request_through_the_tool_transport_is_a_listed_site(self) -> None:
        """Allow list of HTTP client use: the places that hand a request to the transport
        of the tools, each with its method. One of them posts to the send address."""
        self.assertEqual(request_site_offences(service_trees()), [])
        found = {
            (name, *site) for name, tree in service_trees().items() for site in request_sites(tree)
        }
        for site, reason in REQUEST_SITES.items():
            self.assertTrue(reason, site)
        send_site = (BROKER_GOOGLE, SEND_FUNCTION, "request_json", "'POST'")
        self.assertIn(send_site, found)
        self.assertIn((BROKER_CLIENT, "BrokerClient.call", "self._transport", "'POST'"), found)
        # The sites that write a method other than a read: the broker call, the search
        # query, the token refresh and the send. No tool of the plugin posts anywhere else.
        posting = sorted(
            site[:2] for site in found if site[3] not in ("'GET'", "method", "transport")
        )
        self.assertLessEqual(
            set(posting),
            {
                (BROKER_CLIENT, "BrokerClient.call"),
                ("a3_assistant/search_tools.py", "_search"),
                (BROKER_GOOGLE, "TokenSource._refresh"),
                (BROKER_GOOGLE, SEND_FUNCTION),
            },
        )

    def test_the_gmail_base_address_is_used_for_two_reads_one_draft_and_the_send(self) -> None:
        self.assertEqual(files_mentioning(GMAIL_BASE_NAME), [MAIL_CLIENT, BROKER_GOOGLE])
        # The broker module imports it and uses it once, for the send address.
        self.assertEqual(
            mentions(tree_of(BROKER_GOOGLE), GMAIL_BASE_NAME),
            [(MODULE, "import"), (MODULE, "name")],
        )
        # The mail client: the definition, and three requests through its one request
        # method. Two are reads; the third posts to the drafts collection.
        client = tree_of(MAIL_CLIENT)
        self.assertEqual(
            mentions(client, GMAIL_BASE_NAME),
            [
                (MODULE, "name"),
                ("GoogleClient.create_draft", "name"),
                ("GoogleClient.get_message", "name"),
                ("GoogleClient.list_message_ids", "name"),
            ],
        )
        requests = sorted(
            (scope, node.args[0].value, ast.unparse(node.args[1]))
            for scope, node in scoped(client)
            if isinstance(node, ast.Call)
            and self_attribute(node.func) == "_call"
            and isinstance(node.args[0], ast.Constant)
            and GMAIL_BASE_NAME in ast.unparse(node)
        )
        self.assertEqual(
            [(scope, method) for scope, method, _ in requests],
            [
                ("GoogleClient.create_draft", "POST"),
                ("GoogleClient.get_message", "GET"),
                ("GoogleClient.list_message_ids", "GET"),
            ],
        )
        self.assertEqual(
            requests[0][2].replace('"', "'"), f"f'{{{GMAIL_BASE_NAME}}}/users/me/drafts'"
        )
        # The request method of the client is used inside the client only.
        self.assertEqual(files_mentioning("_call"), [MAIL_CLIENT])

    def test_the_send_address_is_used_by_one_function(self) -> None:
        self.assertEqual(files_mentioning(SEND_URL_NAME), [BROKER_GOOGLE])
        self.assertEqual(
            mentions(tree_of(BROKER_GOOGLE), SEND_URL_NAME),
            [(MODULE, "name"), (MODULE, "text"), (SEND_FUNCTION, "name")],
        )
        # Inside that function it is the address of one POST request.
        function = functions_of(tree_of(BROKER_GOOGLE))[SEND_FUNCTION]
        posts = [
            node
            for node in walk(function)
            if isinstance(node, ast.Call)
            and any(SEND_URL_NAME in ast.unparse(argument) for argument in node.args)
        ]
        self.assertEqual(len(posts), 1)
        self.assertEqual(
            [ast.unparse(argument).replace('"', "'") for argument in posts[0].args],
            ["client.transport", "'POST'", SEND_URL_NAME],
        )

    def test_the_access_token_is_read_in_three_places_and_used_for_a_request_in_two(
        self,
    ) -> None:
        """A second send would need the token: the places that obtain one are counted."""
        readers = {
            name: sorted(
                scope
                for scope, node in scoped(tree)
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "token_provider"
            )
            for name, tree in python_trees().items()
        }
        self.assertEqual(
            {name: scopes for name, scopes in readers.items() if scopes},
            {
                MAIL_CLIENT: ["GoogleClient._call"],
                BROKER_GOOGLE: [SEND_FUNCTION],
                BROKER_SERVICE: ["Broker._best_effort_draft"],
            },
        )
        # The service only warms the token up before a draft: the value is thrown away.
        warm = [
            node
            for node in walk(methods_of(tree_of(BROKER_SERVICE), "Broker")["_best_effort_draft"])
            if isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Attribute)
            and node.value.func.attr == "token_provider"
        ]
        self.assertEqual(len(warm), 1)

    def test_no_mail_library_and_no_third_party_package_is_imported(self) -> None:
        own = first_party_packages()
        self.assertEqual(
            own,
            {
                "a3_assistant",
                "a3_memory",
                "a3_broker",
                "a3_router",
                "a3_operator",
                "a3_state",
                "a3_supervisor",
                "a3_web",
            },
        )
        mail_builders: list[tuple[str, str]] = []
        named: list[tuple[str, str]] = []
        foreign: list[tuple[str, str]] = []
        imported = 0
        module_names = MAIL_MODULES - {"google", "resend", "azure"}
        for name, tree in python_trees().items():
            for module in static_imports(tree):
                imported += 1
                top = module.split(".")[0]
                # No runtime dependency is declared (pyproject.toml), so every import is
                # the standard library or this repository.
                if top not in sys.stdlib_module_names and top not in own:
                    foreign.append((name, module))
                if top == "email":
                    mail_builders.append((name, module))
            for call in dynamic_imports(tree):
                target = call.args[0] if call.args else None
                if (
                    isinstance(target, ast.Constant)
                    and isinstance(target.value, str)
                    and target.value.split(".")[0] == "email"
                ):
                    mail_builders.append((name, target.value))
            # No mail module is named as text either (a name for a later import). The
            # baseline files name a mail skill in order to disable it.
            if name not in BASELINE_FILES:
                named.extend((name, text) for text in strings(tree) if text in module_names)
        self.assertGreater(imported, 200)
        self.assertEqual(mail_imports(python_trees()), [])
        self.assertEqual(named, [])
        self.assertEqual(foreign, [])
        # No file, service or developer tool, loads a module whose name it computes. A
        # module chosen at run time must be written as a fixed name. No developer tool is
        # excused: ``DetectorTests`` shows a computed name in each of them being reported.
        # Two service files of M5 hand the importing function a name instead of a text;
        # each call is listed, and the name it hands over is assigned once in that file,
        # as the fixed text the table states, and is no mail module and no module of the
        # standard library.
        self.assertEqual(
            computed_imports(python_trees()),
            sorted(
                (relative, written)
                for relative, calls in COMPUTED_IMPORTS.items()
                for written in calls
            ),
        )
        self.assertEqual(set(COMPUTED_IMPORTS), {MEMORY_HOOKS, STATE_REGISTRATION})
        for relative, calls in COMPUTED_IMPORTS.items():
            self.assertIn("importlib", CAPABLE_MODULES[relative])
            self.assertEqual(len(calls), 1)
            for written, (holder, module, reason) in calls.items():
                with self.subTest(file=relative, call=written):
                    self.assertTrue(reason)
                    self.assertTrue(written.endswith(f"{holder})"))
                    self.assertEqual(fixed_text_of(relative, holder), module)
                    self.assertFalse(is_mail_module(module))
                    self.assertNotIn(module.split(".")[0], sys.stdlib_module_names)
                    self.assertNotIn(module.split(".")[0], own)
        self.assertGreaterEqual(
            sum(len(dynamic_imports(tree)) for tree in python_trees().values()), 3
        )
        # The standard ``email`` package builds a message and has no network code. One
        # module builds a message with it: the mail client, for the draft and for the
        # approved send. The bucket client of the state sync imports the package for one
        # name, the header type ``Message``, which it writes once, as the annotation of a
        # parameter of its redirect handler.
        self.assertEqual(
            sorted(mail_builders),
            [(MAIL_CLIENT, "email.message"), (STATE_BUCKET, "email.message")],
        )
        self.assertEqual(
            sorted(
                relative
                for (module, _), files in library_uses(service_trees()).items()
                if module.split(".")[0] == "email"
                for relative in files
            ),
            [MAIL_CLIENT, STATE_BUCKET],
        )
        self.assertIn(STATE_BUCKET, library_uses(service_trees())[("email.message", "Message")])
        self.assertEqual(
            library_uses(service_trees())[("email.message", "EmailMessage")], {MAIL_CLIENT}
        )
        bucket_tree = tree_of(STATE_BUCKET)
        message_uses = [
            node
            for node in walk(bucket_tree)
            if isinstance(node, ast.Name) and node.id == "Message"
        ]
        annotations = [
            argument.annotation
            for node in walk(bucket_tree)
            if isinstance(node, ast.FunctionDef) and node.name == "redirect_request"
            for argument in node.args.args
        ]
        self.assertEqual(len(message_uses), 1)
        self.assertIn(message_uses[0], annotations)

    def test_no_test_imports_a_mail_library(self) -> None:
        """Tests hold fakes, not a mailbox: none of them imports a module that could send."""
        self.assertEqual(mail_imports(trees_of_tests()), [])

    def test_no_code_starts_a_mail_program(self) -> None:
        """A program is started by a process module or by an attribute such as
        ``os.system``. Both are found in every form: an import, a from-import under any
        alias, an attribute chain, a lookup with a fixed name (``program_starters``)."""
        starters = program_starters(python_trees())
        self.assertLessEqual(starters, set(PROGRAM_STARTERS) | set(SERVICE_PROGRAM_STARTERS))
        self.assertIn(WORKFLOW_TOOL, starters)
        self.assertEqual(starters & set(service_trees()), set(SERVICE_PROGRAM_STARTERS))
        # The files that may start a program are tools of the developer; none of them
        # names a mail program. ``DeveloperToolTests`` shows that no service loads one.
        for starter in sorted(starters):
            with self.subTest(starter=starter):
                self.assertIsNone(MAIL_WORD.search(text_files()[starter]))

    def test_no_mail_protocol_or_mail_program_is_named_outside_the_baseline(self) -> None:
        named = {
            name for name, text in text_files().items() if MAIL_WORD.search(judged_text(name, text))
        }
        self.assertLessEqual(named, set(BASELINE_FILES))
        # The committed baseline file names the mail skills, as list items only.
        baseline_file = HERMES_CONFIG_DIR + "security-baseline.yaml"
        self.assertIsNotNone(MAIL_WORD.search(text_files()[baseline_file]))
        self.assertEqual(
            len(DISABLED_SKILL_ITEM.findall(text_files()[baseline_file])),
            len(hermes_config.DISABLED_SKILLS),
        )
        # Identifiers are text as well: the same holds for every name in the code.
        offenders = [
            (name, word)
            for name, tree in python_trees().items()
            if name not in BASELINE_FILES
            for word in sorted(identifiers(tree))
            if MAIL_WORD.search(word)
        ]
        self.assertEqual(offenders, [])
        # An ordinary word that only contains a protocol name is not one.
        for word in ("multimap", "minimap", "roadmap", "bitmap", "gossip smtps", "IMAP4"):
            with self.subTest(word=word):
                self.assertEqual(MAIL_WORD.search(word) is not None, word[-1] in "s4")


# --- 2. Broker structure ------------------------------------------------------------------


class BrokerStructureTests(unittest.TestCase):
    """T-SEC-18 (M4): the send call is reachable only behind a spent approval.

    ADR 0046 point 5: two operations, both behind a spent one-shot approval. The broker
    keeps ``send.approve_and_send`` and ``send.execute``; the tests pin exactly these two.
    """

    def test_the_send_function_is_called_from_one_method(self) -> None:
        self.assertEqual(files_mentioning(SEND_FUNCTION), [BROKER_GOOGLE, BROKER_SERVICE])
        self.assertEqual(
            mentions(tree_of(BROKER_GOOGLE), SEND_FUNCTION),
            [(MODULE, "definition"), (MODULE, "text")],
        )
        self.assertEqual(
            mentions(tree_of(BROKER_SERVICE), SEND_FUNCTION),
            [(MODULE, "import"), (f"Broker.{DELIVER_METHOD}", "name")],
        )
        # The method is referred to from the two send operations and from nowhere else:
        # it is never stored, passed on or looked up by name.
        self.assertEqual(files_mentioning(DELIVER_METHOD), [BROKER_SERVICE])
        self.assertEqual(
            mentions(tree_of(BROKER_SERVICE), DELIVER_METHOD),
            [
                ("Broker", "definition"),
                ("Broker._send_approve_and_send", "attribute"),
                ("Broker._send_execute", "attribute"),
            ],
        )

    def test_the_dispatch_table_is_the_published_operation_list_and_is_fixed(self) -> None:
        operations, _ = broker_call_graph()
        self.assertEqual(tuple(operations), OPS)
        self.assertEqual(len(set(operations.values())), len(operations))
        # Written once, read once (the lookup by exact name), never changed afterwards.
        self.assertEqual(
            mentions(tree_of(BROKER_SERVICE), "_ops"),
            [("Broker.__init__", "attribute"), ("Broker._dispatch", "attribute")],
        )
        lookups = [
            ast.unparse(node)
            for node in walk(methods_of(tree_of(BROKER_SERVICE), "Broker")["_dispatch"])
            if isinstance(node, ast.Call) and "_ops" in ast.unparse(node.func)
        ]
        self.assertEqual(lookups, ["self._ops.get(op)"])
        # No other way to pick a method or a function by a name that arrives as data.
        for relative in (BROKER_SERVICE, BROKER_SERVER, BROKER_MAIN):
            names = {node.id for node in walk(tree_of(relative)) if isinstance(node, ast.Name)}
            attributes = {
                node.attr for node in walk(tree_of(relative)) if isinstance(node, ast.Attribute)
            }
            with self.subTest(file=relative):
                self.assertEqual(names & (DYNAMIC_CODE - {"getattr"}), set())
                self.assertEqual(attributes & {"__dict__", "__getattribute__", "__class__"}, set())
        service_names = {
            node.id for node in walk(tree_of(BROKER_SERVICE)) if isinstance(node, ast.Name)
        }
        self.assertNotIn("getattr", service_names)

    def test_two_operations_reach_the_send_and_no_other_does(self) -> None:
        """Two operations, both behind a spent one-shot approval; never one, never three."""
        self.assertEqual(SEND_CAPABLE_OPS, {"send.approve_and_send", "send.execute"})
        self.assertLessEqual(SEND_CAPABLE_OPS, set(OPS))
        operations, graph = broker_call_graph()
        reaching = {
            operation
            for operation, handler in operations.items()
            if DELIVER_METHOD in closure(handler, graph)
        }
        self.assertEqual(reaching, set(SEND_CAPABLE_OPS))
        self.assertIn(OWNER_OPERATION, reaching)
        # Every other operation, by name, with what it can reach.
        for operation, handler in operations.items():
            if operation in SEND_CAPABLE_OPS:
                continue
            with self.subTest(operation=operation):
                reachable = closure(handler, graph)
                self.assertNotIn(DELIVER_METHOD, reachable)
                self.assertNotIn("_send_approve_and_send", reachable)
                self.assertNotIn("_send_execute", reachable)
        self.assertEqual(len(operations) - len(reaching), 10)
        # The entry points reach it only through the table.
        for entry in ("handle", "_dispatch", "_scrubbed", "_note_upstream", "_client"):
            with self.subTest(entry=entry):
                self.assertNotIn(DELIVER_METHOD, closure(entry, graph))

    def test_both_send_operations_spend_an_approval_before_they_deliver(self) -> None:
        methods = methods_of(tree_of(BROKER_SERVICE), "Broker")
        for name in ("_send_approve_and_send", "_send_execute"):
            with self.subTest(method=name):
                method = methods[name]
                # Straight-line code: no branch, loop or handler that could skip a step.
                for node in walk(method):
                    self.assertNotIsInstance(
                        node, (ast.Try, ast.If, ast.For, ast.While, ast.With, ast.Match)
                    )
                statements = [ast.unparse(statement) for statement in method.body]
                consumed = [
                    index
                    for index, statement in enumerate(method.body)
                    if isinstance(statement, ast.Assign)
                    and ast.unparse(statement.targets[0]) == "request"
                    and isinstance(statement.value, ast.Call)
                    and ast.unparse(statement.value.func) == "self._store.consume"
                ]
                self.assertEqual(len(consumed), 1, statements)
                # The last statement delivers what ``consume`` returned, and it is the
                # only reference to the delivering method and to ``consume``.
                self.assertEqual(consumed[0], len(method.body) - 2)
                self.assertEqual(statements[-1], f"return self.{DELIVER_METHOD}(request)")
                source = ast.unparse(method)
                self.assertEqual(source.count(DELIVER_METHOD), 1)
                self.assertEqual(source.count(".consume("), 1)
        # The owner's operation makes its approval itself, from the caller's identity, and
        # spends exactly that one.
        owner = ast.unparse(methods["_send_approve_and_send"])
        self.assertIn("approval = self._store.approve(code, approver)", owner)
        self.assertIn("approval.approval_id", owner)
        self.assertLess(owner.index("self._store.approve("), owner.index("self._store.consume("))
        # The other one makes none: it needs an identifier that no operation gives out.
        self.assertNotIn(".approve(", ast.unparse(methods["_send_execute"]))
        self.assertEqual(
            [
                scope
                for scope, node in scoped(tree_of(BROKER_SERVICE))
                if isinstance(node, ast.Attribute) and node.attr == "approve"
            ],
            ["Broker._send_approve_and_send"],
        )

    def test_the_delivering_method_sends_what_the_store_returned(self) -> None:
        method = methods_of(tree_of(BROKER_SERVICE), "Broker")[DELIVER_METHOD]
        self.assertEqual([argument.arg for argument in method.args.args], ["self", "request"])
        calls = [
            node
            for node in walk(method)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == SEND_FUNCTION
        ]
        self.assertEqual(len(calls), 1)
        self.assertEqual(
            [ast.unparse(argument) for argument in calls[0].args],
            ["self._client()", "request.recipients", "request.subject", "request.body"],
        )
        self.assertEqual(calls[0].keywords, [])
        # The parameter is never replaced inside the method.
        stored = [
            node
            for node in walk(method)
            if isinstance(node, ast.Name)
            and node.id == "request"
            and isinstance(node.ctx, ast.Store)
        ]
        self.assertEqual(stored, [])

    def test_the_service_has_no_request_of_its_own(self) -> None:
        """Everything the service asks of Google goes through the client it was given."""
        service = tree_of(BROKER_SERVICE)
        for name in ("request_json", "urlopen", "_transport", "_call", SEND_URL_NAME):
            with self.subTest(name=name):
                self.assertEqual(mentions(service, name), [])
        # ``transport`` appears only where ``build_broker`` wires the client together.
        self.assertLessEqual(
            {scope for scope, _ in mentions(service, "transport")}, {MODULE, "build_broker"}
        )
        self.assertNotIn("attribute", {kind for _, kind in mentions(service, "transport")})
        used: set[str] = set()
        for node in walk(service):
            if not isinstance(node, ast.Attribute):
                continue
            holder = ast.unparse(node.value)
            if holder in ("self._client()", "self._google"):
                used.add(node.attr)
        self.assertEqual(
            used,
            {
                "list_events",
                "insert_event",
                "list_message_ids",
                "get_message",
                "create_draft",
                "token_provider",
            },
        )

    def test_the_http_front_end_reaches_the_service_only_through_handle(self) -> None:
        for relative in (BROKER_SERVER, BROKER_MAIN):
            tree = tree_of(relative)
            for name in (
                SEND_FUNCTION,
                SEND_URL_NAME,
                DELIVER_METHOD,
                "consume",
                "approve",
                "_store",
                "_ops",
                "_dispatch",
                "request_json",
            ):
                with self.subTest(file=relative, name=name):
                    self.assertEqual(mentions(tree, name), [])
            with self.subTest(file=relative):
                self.assertNotIn("a3_broker.google", static_imports(tree))
                self.assertNotIn("a3_broker.store", static_imports(tree))
        handled = sorted(
            ast.unparse(node)
            for node in walk(tree_of(BROKER_SERVER))
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "handle"
        )
        self.assertEqual(handled, ["broker.handle('health', {})", "broker.handle(op, args)"])
        self.assertEqual(mentions(tree_of(BROKER_MAIN), "handle"), [])


# --- 3. Broker behaviour ------------------------------------------------------------------


class Mailbox:
    """The real broker and its real approval store over a test double for Google.

    ``events`` lists, in the order they happened: every ``approve`` and ``consume`` of the
    store (with the refusal code when one was refused) and every request that reached the
    send address of the fake mailbox.
    """

    def __init__(self) -> None:
        self.google = FakeGoogle()
        self.clock = FakeClock()
        self.events: list[str] = []
        self.pending_at_send: list[int] = []
        self.approval_ids: list[str] = []
        config = BrokerConfig(
            owner_user_id=OWNER_ID,
            allowlist=Allowlist.from_text(FRIEND),
            key=BROKER_KEY,
            owner_chat_id=OWNER_CHAT,
        )
        self.store: ApprovalStore = make_store(config, clock=self.clock)
        client = GoogleClient(transport=self._transport, token_provider=lambda: ACCESS_TOKEN)
        self.broker = Broker(config=config, google=client, store=self.store, clock=self.clock)
        self.answers: list[dict[str, Any]] = []

    def _transport(
        self, method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float
    ) -> HttpResponse:
        if SEND_PATH in url:
            self.events.append("send")
            self.pending_at_send.append(len(self.store.pending()))
        return self.google(method, url, headers, body, timeout)

    def _recorded(self, name: str, real: Callable[..., Any]) -> Callable[..., Any]:
        def call(*args: Any, **kwargs: Any) -> Any:
            try:
                result = real(*args, **kwargs)
            except StoreError as exc:
                self.events.append(f"{name} refused: {exc.code}")
                raise
            self.events.append(name)
            if name == "approve":
                self.approval_ids.append(result.approval_id)
            return result

        return call

    @contextlib.contextmanager
    def watch(self) -> Iterator[None]:
        """Record the store's ``approve`` and ``consume`` calls while the block runs."""
        approve = self._recorded("approve", self.store.approve)
        consume = self._recorded("consume", self.store.consume)
        with (
            mock.patch.object(self.store, "approve", side_effect=approve),
            mock.patch.object(self.store, "consume", side_effect=consume),
        ):
            yield

    def call(self, operation: str, args: Mapping[str, Any] | None = None) -> dict[str, Any]:
        answer = self.broker.handle(operation, {} if args is None else args)
        self.answers.append(answer)
        return answer

    def file(self) -> dict[str, Any]:
        answer = self.call("send.request", {**MAIL, "origin_platform": "telegram"})
        assert answer.get("ok") is True, answer
        return answer

    def sent(self) -> int:
        return len(self.google.sends())


class BrokerBehaviourTests(unittest.TestCase):
    """T-SEC-18 (M4): the real broker over a fake Google sends only for the owner's command."""

    def setUp(self) -> None:
        self.box = Mailbox()

    def test_no_other_operation_causes_a_send_whatever_it_is_given(self) -> None:
        filed = self.box.file()
        self.assertEqual(self.box.sent(), 0)
        forged: tuple[Any, ...] = (
            "",
            "approved",
            "always",
            "0" * 32,
            filed["code"],
            filed["request_id"],
            filed["content_hash"],
            filed["draft_id"],
            OWNER_ID,
            BROKER_KEY,
            True,
            None,
        )
        tried: list[str] = []
        with self.box.watch():
            for operation in OPS:
                if operation == OWNER_OPERATION:
                    continue
                for approval_id in forged:
                    # Everything a caller could add in the hope of being let through.
                    attack = {
                        **MAIL,
                        "code": filed["code"],
                        "request_id": filed["request_id"],
                        "approval_id": approval_id,
                        "approver": dict(OWNER),
                        "approved": True,
                        "confirm": True,
                        "send": True,
                        "origin_platform": "telegram",
                        "calendar_id": "primary",
                        "time_min": "2026-11-12T00:00:00Z",
                        "time_max": "2026-11-13T00:00:00Z",
                        "event": {"summary": "Lunch"},
                        "query": "in:inbox",
                        "message_id": "m1",
                        "message_format": "full",
                    }
                    with self.subTest(operation=operation, approval_id=repr(approval_id)):
                        answer = self.box.call(operation, attack)
                        self.assertIsInstance(answer.get("ok"), bool)
                        self.assertIsNot(answer.get("sent"), True)
                        self.assertEqual(self.box.sent(), 0)
                tried.append(operation)
        self.assertEqual(sorted(tried), sorted(set(OPS) - {OWNER_OPERATION}))
        self.assertEqual(len(tried), 11)
        self.assertNotIn("send", self.box.events)
        # No operation of the eleven made an approval; the forged ones were refused by the
        # store before anything else happened.
        self.assertNotIn("approve", self.box.events)
        self.assertNotIn("consume", self.box.events)
        self.assertEqual(
            {event for event in self.box.events if event.startswith("consume")},
            {"consume refused: no_approval"},
        )

    def test_operation_names_are_matched_exactly(self) -> None:
        filed = self.box.file()
        near_misses = (
            "send",
            "send.send",
            "send.now",
            "send.approve",
            "send.approve-and-send",
            "send.approve_and_send ",
            " send.approve_and_send",
            "send.approve_and_send\n",
            "SEND.APPROVE_AND_SEND",
            "send.execute.now",
            "gmail.send",
            "gmail.send_message",
            "gmail.messages.send",
            "messages.send",
            "drafts.send",
            DELIVER_METHOD,
            "_send_approve_and_send",
            "_send_execute",
            SEND_FUNCTION,
            "handle",
            "__init__",
        )
        for name in near_misses:
            with self.subTest(operation=name):
                self.assertNotIn(name, OPS)
                answer = self.box.call(name, {"code": filed["code"], "approver": dict(OWNER)})
                self.assertIs(answer["ok"], False)
                self.assertEqual(answer["error"]["code"], "unknown_op")
        self.assertEqual(self.box.sent(), 0)
        self.assertEqual(len(self.box.store.pending()), 1)

    def test_the_owner_operation_spends_the_approval_before_the_send_request(self) -> None:
        filed = self.box.file()
        with self.box.watch():
            answer = self.box.call(
                OWNER_OPERATION, {"code": filed["code"], "approver": dict(OWNER)}
            )
            self.assertIs(answer.get("sent"), True, answer)
            # The order: the approval is made, it is spent, and only then does a request
            # leave for the send address. One of each.
            self.assertEqual(self.box.events, ["approve", "consume", "send"])
            # At the moment of the request the store held neither the request nor an
            # approval, so the same call could not be made a second time.
            self.assertEqual(self.box.pending_at_send, [0])
            again = self.box.call(OWNER_OPERATION, {"code": filed["code"], "approver": dict(OWNER)})
            self.assertEqual(again["error"]["code"], "unknown_code")
            replay = self.box.call(
                "send.execute",
                {
                    **MAIL,
                    "request_id": filed["request_id"],
                    "approval_id": self.box.approval_ids[0],
                },
            )
            self.assertEqual(replay["error"]["code"], "no_approval")
        self.assertEqual(self.box.sent(), 1)
        self.assertEqual(self.box.events.count("send"), 1)

    def test_a_refused_approval_reaches_neither_consume_nor_the_network(self) -> None:
        filed = self.box.file()
        strangers: tuple[dict[str, Any], ...] = (
            {"platform": "telegram", "user_id": STRANGER_ID, "chat_id": STRANGER_ID},
            {"platform": "telegram", "user_id": OWNER_ID, "chat_id": GROUP_CHAT},
            {"platform": "api_server", "user_id": OWNER_ID, "chat_id": OWNER_CHAT},
            {"platform": "cron", "user_id": OWNER_ID, "chat_id": OWNER_CHAT},
            {},
        )
        with self.box.watch():
            for approver in strangers:
                with self.subTest(approver=approver):
                    answer = self.box.call(
                        OWNER_OPERATION, {"code": filed["code"], "approver": approver}
                    )
                    self.assertIs(answer["ok"], False)
            missing = self.box.call(OWNER_OPERATION, {"code": filed["code"]})
            self.assertIs(missing["ok"], False)
        self.assertEqual(len(self.box.events), len(strangers) + 1)
        for event in self.box.events:
            self.assertTrue(event.startswith("approve refused: "), event)
        self.assertEqual(self.box.sent(), 0)
        self.assertEqual(len(self.box.store.pending()), 1)

    def test_the_second_send_operation_needs_an_identifier_that_no_answer_holds(self) -> None:
        """``send.execute`` spends an existing approval. Its identifier is made inside the
        owner's operation and spent there, and no operation ever returns one."""
        first = self.box.file()
        with self.box.watch():
            for operation, args in (
                ("health", {}),
                ("send.pending", {}),
                ("send.describe", {"code": first["code"]}),
                (OWNER_OPERATION, {"code": first["code"], "approver": dict(OWNER)}),
                ("send.pending", {}),
                ("health", {}),
            ):
                self.box.call(operation, args)
            second = self.box.file()
            # A failing send as well: Google refuses, the answer still holds no identifier.
            self.box.google.echo_secrets = True
            failed = self.box.call(
                OWNER_OPERATION, {"code": second["code"], "approver": dict(OWNER)}
            )
            self.assertIs(failed["ok"], False)
            self.box.google.echo_secrets = False
            third = self.box.file()
            self.box.call(OWNER_OPERATION, {"code": third["code"], "approver": dict(STRANGER)})
        self.assertEqual(len(self.box.approval_ids), 2)
        text = json.dumps(self.box.answers)
        for approval_id in self.box.approval_ids:
            self.assertGreaterEqual(len(approval_id), 16)
            self.assertNotIn(approval_id, text)
        self.assertNotIn("approval_id", text)

    def test_with_an_approval_the_second_operation_spends_it_before_the_request(self) -> None:
        """The approval is made here by a test-only shortcut into the store."""
        filed = self.box.file()
        approval = self.box.store.approve(filed["code"], Approver("telegram", OWNER_ID, OWNER_CHAT))
        ids = {"request_id": filed["request_id"], "approval_id": approval.approval_id}
        with self.box.watch():
            answer = self.box.call("send.execute", {**MAIL, **ids})
            self.assertIs(answer.get("sent"), True, answer)
            self.assertEqual(self.box.events, ["consume", "send"])
            self.assertEqual(self.box.pending_at_send, [0])
            replay = self.box.call("send.execute", {**MAIL, **ids})
            self.assertEqual(replay["error"]["code"], "no_approval")
        self.assertEqual(self.box.sent(), 1)


# --- 4. Router and operator ---------------------------------------------------------------


class RouterAndOperatorTests(unittest.TestCase):
    """T-SEC-18 (M4): neither the router nor the operator package names the broker.

    What this shows is that no code of these packages is written to call the broker. It
    does not exclude a request that is forwarded to an address taken from the environment
    with a body supplied by the caller; the broker would still need its own key in the
    request, which neither package reads.
    """

    PACKAGES: tuple[str, ...] = ("src/a3_router/", "src/a3_operator/")
    BROKER_WORD = re.compile(r"broker|approve[_-](?:and[_-])?send|/v1/call", re.I)

    def trees(self) -> dict[str, ast.Module]:
        found = {
            name: tree for name, tree in python_trees().items() if name.startswith(self.PACKAGES)
        }
        self.assertGreater(len(found), 10)
        return found

    def test_neither_package_imports_the_broker_or_the_plugin(self) -> None:
        # Each package imports the standard library and itself only. A module chosen at
        # run time is covered by the repository scan: its name must be fixed text, and the
        # next test shows that no text of these packages names the broker.
        foreign = [
            (name, module)
            for name, tree in self.trees().items()
            for module in static_imports(tree)
            if module.split(".")[0] not in sys.stdlib_module_names
            and not name.startswith(f"src/{module.split('.')[0]}/")
        ]
        self.assertEqual(foreign, [])

    def test_neither_package_names_the_broker_its_address_or_an_operation(self) -> None:
        """Without the broker's address, its key variable and an operation name, a request
        of these packages cannot be a broker call: the broker answers one path, with its
        own key, and looks the operation up by exact name."""
        in_text = [
            (name, text[:40])
            for name, tree in self.trees().items()
            for text in strings(tree)
            if self.BROKER_WORD.search(text) or OPERATION_NAME.match(text.strip())
        ]
        self.assertEqual(in_text, [])
        in_names = [
            (name, word)
            for name, tree in self.trees().items()
            for word in sorted(identifiers(tree))
            if self.BROKER_WORD.search(word)
        ]
        self.assertEqual(in_names, [])
        # The body of a broker request is a JSON object with the key "op". Neither package
        # writes that key, so neither builds such a body.
        writes_op = [name for name, tree in self.trees().items() if "op" in strings(tree)]
        self.assertEqual(writes_op, [])


# --- 5. Plugin ----------------------------------------------------------------------------

COMMAND = "approve_send_command"
EXPORT_LIST = "__all__"
# The two functions of the send module in which a send-capable operation name is written.
HOLDER_SCOPES: tuple[str, ...] = ("_owner_refusal", "_send_once")
# Every name of the send module that can reach one of those two functions: the owner's
# command handler, the function it runs, the two holders, and the export list, which names
# the command as text. Anything else that reaches one is a second way to ask for a send.
REACHING_NAMES: frozenset[str] = frozenset({COMMAND, "_run_command", *HOLDER_SCOPES, EXPORT_LIST})
# What other shipped modules may take from the send module.
# ``pending_count`` (M6, T-PRO-02): the evening recap counts the send requests that wait for
# the owner. It calls the broker's existing read-only ``send.pending`` listing, the one the
# owner's command shows, and only counts its rows; the plugin entry hands it to the
# proactive hooks as a plain counter. It is not in ``REACHING_NAMES``, so the reaching scan
# fails the day it can reach a function that names a send operation.
SEND_MODULE_USERS: dict[str, frozenset[str]] = {
    PLUGIN_ENTRY: frozenset(
        {
            "configure",
            "COMMAND_NAME",
            COMMAND,
            "COMMAND_DESCRIPTION",
            "COMMAND_ARGS_HINT",
            "pending_count",
        }
    ),
    PLUGIN_MANIFEST: frozenset({"TOOL"}),
}
SEND_MODULE_NAME = "send_tools"
# What the send module imports: these standard library modules and these modules of the
# plugin. None of them finds an object by a dotted path or a name given as text
# (``pkgutil``, ``pydoc``, ``operator``, ``importlib``, ``inspect``, ``sys``, ``gc`` would).
# A new import fails until it is added here.
SEND_MODULE_IMPORTS: frozenset[str] = frozenset(
    {
        "__future__",
        "hashlib",
        "json",
        "re",
        "threading",
        "time",
        "collections",
        "collections.abc",
        "dataclasses",
        "typing",
        ".email_tools",
        ".google_client",
        ".broker_client",
        ".common",
        ".guard",
    }
)
# The five operations of the read and draft client, the only names its helper passes on.
READ_AND_DRAFT_OPS: frozenset[str] = frozenset(
    {
        "calendar.list_events",
        "calendar.insert_event",
        "gmail.list_message_ids",
        "gmail.get_message",
        "gmail.create_draft",
    }
)
RESULT_HELPER = "_result"
IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# The only files outside the broker package whose code names the broker at all.
BROKER_NAMING_FILES: frozenset[str] = frozenset(
    {
        PLUGIN_ENTRY,
        BROKER_CLIENT,
        SEND_TOOLS,
        "a3_assistant/isolation.py",
        # M7: the supervisor starts the broker, gives it its port and key and reads its
        # /health; it holds no broker client and makes no broker call.
        "src/a3_supervisor/config.py",
        "src/a3_supervisor/health.py",
        "src/a3_supervisor/supervisor.py",
    }
)
BROKER_CALL = "broker.call"


def _target_names(target: ast.AST) -> list[str]:
    if isinstance(target, ast.Name):
        return [target.id]
    if isinstance(target, ast.Attribute):
        return [target.attr]
    if isinstance(target, (ast.Tuple, ast.List)):
        return [name for item in target.elts for name in _target_names(item)]
    if isinstance(target, (ast.Starred, ast.Subscript)):
        return _target_names(target.value)
    return []


def bound_blocks(tree: ast.Module) -> dict[str, list[ast.AST]]:
    """Every name a module binds beyond one function call, with the code it stands for.

    - A function, method, nested function or class, at any depth, under its own name: the
      whole definition, with every lambda and nested definition inside it.
    - A value assigned at module level or in a class body, under each name it is assigned
      to: a lambda, a call, a table of functions, an instance.
    - Every other statement at module level, under ``<module>``.

    Names are not qualified: two definitions with one name are one block. That can only
    add reachability, never hide it.
    """
    blocks: dict[str, list[ast.AST]] = {MODULE: []}

    def bind(name: str, node: ast.AST) -> None:
        blocks.setdefault(name, []).append(node)

    def statements(body: list[ast.stmt], owner: str) -> None:
        for statement in body:
            if isinstance(statement, DEFINITIONS):
                continue
            names: list[str] = []
            value: ast.AST | None = None
            if isinstance(statement, ast.Assign):
                names = [name for target in statement.targets for name in _target_names(target)]
                value = statement.value
            elif isinstance(statement, (ast.AnnAssign, ast.AugAssign)):
                names, value = _target_names(statement.target), statement.value
            if names and value is not None:
                for name in names:
                    bind(name, value)
            else:
                bind(owner, statement)

    statements(tree.body, MODULE)
    for node in walk(tree):
        if isinstance(node, DEFINITIONS):
            bind(node.name, node)
            if isinstance(node, ast.ClassDef):
                statements(node.body, node.name)
    return blocks


def references(nodes: Iterable[ast.AST]) -> set[str]:
    """Every name ``nodes`` read: variables, attributes, imported names, and every word of
    every text. A lookup by name needs the name as text, alone (``"_send_once"``) or as
    the last part of a dotted path (``"a3_assistant.send_tools:_send_once"``), so each
    word that is spelled like a name counts. A text that is a statement of its own (a
    docstring) is never a value and is not read."""
    found: set[str] = set()
    for node in nodes:
        unused = {
            id(child.value)
            for child in (node, *walk(node))
            if isinstance(child, ast.Expr) and isinstance(child.value, ast.Constant)
        }
        for child in walk(node):
            if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Load):
                found.add(child.id)
            elif isinstance(child, ast.Attribute) and isinstance(child.ctx, ast.Load):
                found.add(child.attr)
            elif isinstance(child, ast.Constant) and id(child) not in unused:
                if isinstance(child.value, str):
                    found.update(IDENTIFIER.findall(child.value))
                elif isinstance(child.value, bytes):
                    found.update(IDENTIFIER.findall(child.value.decode("latin-1")))
            elif isinstance(child, ast.alias):
                found.update(part for part in (*child.name.split("."), child.asname) if part)
    return found


def send_module_imports(tree: ast.Module) -> list[str]:
    """Every module the send module imports, at any depth: an absolute name as written, a
    relative one with its dots (``from . import guard`` and ``from .guard import x`` both
    give ``.guard``)."""
    names: list[str] = []
    for node in walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            dots = "." * node.level
            if node.module:
                names.append(dots + node.module)
            else:
                names.extend(dots + alias.name for alias in node.names)
    return names


def holds_send_operation(nodes: Iterable[ast.AST]) -> bool:
    return any(SEND_OPERATION_TEXT.search(text) for node in nodes for text in strings(node))


def reaching_names(tree: ast.Module) -> tuple[set[str], set[str]]:
    """``(holders, reaching)``: the names of ``tree`` whose code holds the text of a
    send-capable operation, and the names from which such code can be reached."""
    blocks = bound_blocks(tree)
    graph = {name: (references(nodes) & set(blocks)) - {name} for name, nodes in blocks.items()}
    holders = {name for name, nodes in blocks.items() if holds_send_operation(nodes)}
    reaching = {name for name in blocks if closure(name, graph) & holders}
    return holders, reaching


def send_module_offences(tree: ast.Module) -> list[str]:
    """What is wrong with the send module, as sentences; empty when nothing is.

    1. The text of a send-capable operation is written only in the two holder functions,
       and there only as the fixed first argument of ``broker.call``.
    2. The names that can reach a holder are exactly ``REACHING_NAMES``.
    3. Nothing looks a name up at run time, and the broker's ``call`` is never stored or
       passed on: it is called, with the operation as fixed text.
    4. It imports only the modules of ``SEND_MODULE_IMPORTS``, none of which finds an
       object by a dotted path.
    """
    offences: list[str] = []
    for module in sorted(set(send_module_imports(tree)) - SEND_MODULE_IMPORTS):
        offences.append(f"the send module imports {module}")
    first_arguments = {
        id(node.args[0]): ast.unparse(node.func)
        for node in walk(tree)
        if isinstance(node, ast.Call) and node.args
    }
    written: list[str] = []
    for scope, node in scoped(tree):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
            continue
        if not SEND_OPERATION_TEXT.search(node.value):
            continue
        written.append(scope)
        if scope not in HOLDER_SCOPES:
            offences.append(f"a send-capable operation name is written in {scope}")
        if node.value != OWNER_OPERATION:
            offences.append(f"{scope} writes an operation name other than {OWNER_OPERATION}")
        if first_arguments.get(id(node)) != BROKER_CALL:
            offences.append(f"{scope} holds the operation name outside a {BROKER_CALL} call")
    if sorted(written) != sorted(HOLDER_SCOPES):
        offences.append(f"the operation name is written in {sorted(written)}")

    holders, reaching = reaching_names(tree)
    for name in sorted(holders - set(HOLDER_SCOPES)):
        offences.append(f"{name} holds a send-capable operation name")
    for name in sorted(reaching - REACHING_NAMES):
        offences.append(f"{name} can reach a send-capable broker call")
    for name in sorted(REACHING_NAMES - reaching):
        offences.append(f"{name} no longer reaches a send-capable broker call")

    for scope, node in scoped(tree):
        if isinstance(node, ast.Name) and node.id in DYNAMIC_CODE - {"getattr"}:
            offences.append(f"{scope} uses {node.id}")
        elif isinstance(node, ast.Attribute) and node.attr in DYNAMIC_ATTRIBUTES:
            offences.append(f"{scope} uses {node.attr}")
        elif isinstance(node, ast.Call) and ast.unparse(node.func) == "getattr":
            looked_up = node.args[1] if len(node.args) > 1 else None
            if not (isinstance(looked_up, ast.Constant) and isinstance(looked_up.value, str)):
                offences.append(f"{scope} looks an attribute up by a computed name")
    called = {
        id(node.func)
        for node in walk(tree)
        if isinstance(node, ast.Call)
        and node.args
        and isinstance(node.args[0], ast.Constant)
        and isinstance(node.args[0].value, str)
    }
    for scope, node in scoped(tree):
        if isinstance(node, ast.Attribute) and node.attr == "call" and id(node) not in called:
            offences.append(f"{scope} uses a broker call without a fixed operation name")
    return offences


def result_helper_offences(tree: ast.Module) -> list[str]:
    """What is wrong with how the read and draft client uses the one helper that passes an
    operation name on to the broker; empty when nothing is.

    The helper is called five times, each time with one of the five read and draft
    operations as fixed text, and it is never stored or handed on. A sixth call, and a
    call with a computed name, are offences whether the name is a constant or not.
    """
    offences: list[str] = []
    calls = [
        node
        for node in walk(tree)
        if isinstance(node, ast.Call)
        and (
            (isinstance(node.func, ast.Attribute) and node.func.attr == RESULT_HELPER)
            or (isinstance(node.func, ast.Name) and node.func.id == RESULT_HELPER)
        )
    ]
    named: list[str] = []
    for call in calls:
        first = call.args[0] if call.args else None
        if not (isinstance(first, ast.Constant) and isinstance(first.value, str)):
            offences.append("the helper is called with an operation name that is not fixed text")
        elif first.value not in READ_AND_DRAFT_OPS:
            offences.append("the helper is called with an operation outside read and draft")
        else:
            named.append(first.value)
    if len(calls) != len(READ_AND_DRAFT_OPS):
        offences.append(f"the helper is called {len(calls)} times")
    if sorted(named) != sorted(READ_AND_DRAFT_OPS) and not offences:
        offences.append("the helper is not called once per read and draft operation")
    called = {id(call.func) for call in calls}
    for scope, node in scoped(tree):
        if (
            isinstance(node, (ast.Attribute, ast.Name))
            and (node.attr if isinstance(node, ast.Attribute) else node.id) == RESULT_HELPER
            and id(node) not in called
        ):
            offences.append(f"{scope} uses the helper without calling it")
        elif isinstance(node, ast.Constant) and node.value == RESULT_HELPER:
            offences.append(f"{scope} names the helper as text")
    return offences


def registration_offences(tree: ast.Module) -> list[str]:
    """What is wrong with how the plugin entry point uses the owner's command handler.

    It must be referred to once, as the second positional argument of the one
    ``register_command`` call, and by no other call in any position or keyword.
    """
    offences: list[str] = []
    found = mentions(tree, COMMAND)
    if found != [("register", "attribute")]:
        offences.append(f"the command handler is referred to as {found}")
    handler = f"{SEND_MODULE_NAME}.{COMMAND}"
    takers = [
        node
        for node in walk(tree)
        if isinstance(node, ast.Call)
        and any(
            COMMAND in ast.unparse(argument)
            for argument in (*node.args, *(keyword.value for keyword in node.keywords))
        )
    ]
    if len(takers) != 1:
        offences.append(f"{len(takers)} calls take the command handler")
    for call in takers:
        positional = [ast.unparse(argument) for argument in call.args]
        if ast.unparse(call.func) != "register_command":
            offences.append(f"the command handler is passed to {ast.unparse(call.func)}")
        elif positional != [f"{SEND_MODULE_NAME}.COMMAND_NAME", handler]:
            offences.append("register_command does not get the command name and the handler")
        if any(COMMAND in ast.unparse(keyword.value) for keyword in call.keywords):
            offences.append("the command handler is passed by keyword")
    sources = [
        ast.unparse(node.value)
        for node in walk(tree)
        if isinstance(node, ast.Assign)
        and any(
            isinstance(target, ast.Name) and target.id == "register_command"
            for target in node.targets
        )
    ]
    if [source.replace('"', "'") for source in sources] != [
        "getattr(ctx, 'register_command', None)"
    ]:
        offences.append("register_command is not the command registration of the context")
    return offences


def cross_module_offences(trees: Mapping[str, ast.Module]) -> list[str]:
    """What is wrong with how the other shipped modules refer to the send module."""
    offences: list[str] = []
    for name in sorted(REACHING_NAMES - {COMMAND, EXPORT_LIST}):
        for relative in files_mentioning(name, trees):
            if relative != SEND_TOOLS:
                offences.append(f"{relative} refers to {name}")
    for relative in files_mentioning(COMMAND, trees):
        if relative not in (PLUGIN_ENTRY, SEND_TOOLS):
            offences.append(f"{relative} refers to {COMMAND}")
    for relative, tree in trees.items():
        if relative == SEND_TOOLS:
            continue
        allowed = SEND_MODULE_USERS.get(relative, frozenset())
        for node in walk(tree):
            if isinstance(node, ast.ImportFrom):
                if any(alias.name == "*" for alias in node.names):
                    offences.append(f"{relative} imports every name of a module")
                if (node.module or "").split(".")[-1] == SEND_MODULE_NAME:
                    offences.append(f"{relative} imports names out of the send module")
            if isinstance(node, ast.alias) and node.name.split(".")[-1] == SEND_MODULE_NAME:
                if node.asname is not None:
                    offences.append(f"{relative} imports the send module under another name")
                if relative not in SEND_MODULE_USERS:
                    offences.append(f"{relative} imports the send module")
            if isinstance(node, ast.Name) and node.id == SEND_MODULE_NAME:
                if relative not in SEND_MODULE_USERS:
                    offences.append(f"{relative} uses the send module")
            if isinstance(node, ast.Attribute) and node.attr not in allowed:
                holder = node.value
                last = (
                    holder.id
                    if isinstance(holder, ast.Name)
                    else holder.attr
                    if isinstance(holder, ast.Attribute)
                    else ""
                )
                if last == SEND_MODULE_NAME:
                    offences.append(f"{relative} takes {node.attr} from the send module")
        # A bare use of the module (passed on, stored) would hide what is taken from it.
        loads = sum(
            1 for node in walk(tree) if isinstance(node, ast.Name) and node.id == SEND_MODULE_NAME
        )
        taken = sum(
            1
            for node in walk(tree)
            if isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == SEND_MODULE_NAME
        )
        if loads != taken:
            offences.append(f"{relative} uses the send module other than by attribute")
    return sorted(set(offences))


class PluginSideTests(unittest.TestCase):
    """T-SEC-18 (M4): in the agent process only the owner's command asks for a send.

    "Service code" below is every shipped Python file that is not a developer tool; the
    tools are held by ``DeveloperToolTests``.
    """

    def test_operation_names_outside_the_broker(self) -> None:
        named: dict[str, set[str]] = {}
        for name, tree in service_trees().items():
            if name.startswith(BROKER_PREFIX):
                continue
            found = {text for text in strings(tree) if OPERATION_NAME.match(text) and text in OPS}
            if found:
                named[name] = found
        self.assertEqual(
            named,
            {
                BROKER_CLIENT: {
                    "calendar.list_events",
                    "calendar.insert_event",
                    "gmail.list_message_ids",
                    "gmail.get_message",
                    "gmail.create_draft",
                },
                SEND_TOOLS: {
                    "send.request",
                    "send.describe",
                    "send.pending",
                    "send.cancel",
                    OWNER_OPERATION,
                },
            },
        )
        # ``send.execute`` is written nowhere outside the broker, in code or in text, and
        # no text outside the broker and the send module holds a piece of either name.
        holders = [name for name, text in text_files().items() if "send.execute" in text]
        self.assertIn(BROKER_SERVICE, holders)
        self.assertLessEqual(set(holders), {BROKER_SERVICE} | SEND_OPERATION_NAMERS)
        pieces = sorted(
            name
            for name, tree in service_trees().items()
            if not name.startswith(BROKER_PREFIX)
            and any(SEND_OPERATION_TEXT.search(text) for text in strings(tree))
        )
        self.assertEqual(pieces, [SEND_TOOLS])

    def test_every_broker_call_names_its_operation_as_fixed_text(self) -> None:
        """An operation name is never computed, so the lists above are complete."""
        computed: list[tuple[str, str]] = []
        uncalled: list[tuple[str, str]] = []
        for name, tree in service_trees().items():
            if name.startswith(BROKER_PREFIX):
                continue
            called = {id(node.func) for node in walk(tree) if isinstance(node, ast.Call)}
            for scope, node in scoped(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "call"
                    and not (node.args and isinstance(node.args[0], ast.Constant))
                ):
                    computed.append((name, scope))
                # The method is always called where it is named: never stored, never
                # passed on, never looked up by its name as text next to a broker.
                if (
                    isinstance(node, ast.Attribute)
                    and node.attr == "call"
                    and id(node) not in called
                ):
                    uncalled.append((name, scope))
        # One place passes a name on: the helper of the read and draft client. Every call
        # of that helper is counted, not only those with a fixed name: there are five,
        # each with one of the five read and draft operations as fixed text, and the
        # helper is used in no other way and in no other file.
        # The restore of the state sync has a method of the same name on another object:
        # ``_Budget.call`` runs a bucket read again until its waiting time is used up. Its
        # three calls are written on the name ``budget``, which is annotated or built as
        # that class, and the file names no broker and imports nothing of the plugin.
        budget_calls = [(STATE_RESTORE, "_stage"), (STATE_RESTORE, "_restore")]
        self.assertEqual(
            sorted(set(computed)),
            sorted([(BROKER_CLIENT, f"BrokerGoogleClient.{RESULT_HELPER}"), *budget_calls]),
        )
        self.assertEqual(len(computed), 4)
        restore = tree_of(STATE_RESTORE)
        receivers = {
            ast.unparse(node.func.value)
            for node in walk(restore)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "call"
        }
        self.assertEqual(receivers, {"budget"})
        bound = {
            ast.unparse(node.annotation)
            for node in walk(restore)
            if isinstance(node, ast.arg) and node.arg == "budget" and node.annotation
        } | {
            ast.unparse(node.value.func)
            for node in walk(restore)
            if isinstance(node, ast.Assign)
            and ast.unparse(node.targets[0]) == "budget"
            and isinstance(node.value, ast.Call)
        }
        self.assertEqual(bound, {"_Budget"})
        self.assertIn("call", methods_of(restore, "_Budget"))
        self.assertNotIn(STATE_RESTORE, BROKER_NAMING_FILES)
        for name, tree in service_trees().items():
            if name.startswith((STATE_PREFIX, MEMORY_PREFIX)):
                self.assertEqual(
                    [word for word in identifiers(tree) if "broker" in word.lower()], [], name
                )
                self.assertEqual(
                    [text for text in strings(tree) if OPERATION_NAME.match(text)], [], name
                )
        self.assertEqual(uncalled, [])
        self.assertEqual(result_helper_offences(tree_of(BROKER_CLIENT)), [])
        self.assertEqual(len(READ_AND_DRAFT_OPS), 5)
        self.assertLessEqual(READ_AND_DRAFT_OPS, set(OPS))
        self.assertEqual(READ_AND_DRAFT_OPS & SEND_CAPABLE_OPS, set())
        self.assertEqual([name for name in READ_AND_DRAFT_OPS if name.startswith("send.")], [])
        self.assertEqual(files_mentioning(RESULT_HELPER), [BROKER_CLIENT])
        # A broker request is written in one place: the body with the key "op" and the
        # call path are text of the client's ``call`` method. The call path is text of
        # nothing else. The key "op" is also written by the state sync, where it is no
        # broker request: the marker service and its client speak their own protocol on a
        # Unix socket (five operations, none of them a name of the dispatch table), and
        # the log module names "op" as a field of a log line. The proactive jobs write it
        # in one place, the read-only "peek" of that marker protocol, sent through the
        # marker client's own ``request`` (M6: the sweep of missed daily slots).
        writers = {
            text: {
                name: sorted(
                    {
                        scope
                        for scope, node in scoped(tree)
                        if isinstance(node, ast.Constant) and node.value == text
                    }
                )
                for name, tree in service_trees().items()
                if not name.startswith(BROKER_PREFIX)
            }
            for text in ("op", "/v1/call")
        }
        self.assertEqual(
            {name: scopes for name, scopes in writers["/v1/call"].items() if scopes},
            {BROKER_CLIENT: [MODULE]},
        )
        self.assertEqual(
            {name: scopes for name, scopes in writers["op"].items() if scopes},
            {
                BROKER_CLIENT: ["BrokerClient.call"],
                "a3_assistant/proactive.py": ["_Run.peek"],
                "src/a3_state/logs.py": [MODULE],
                STATE_SERVICE: [
                    "MarkerClient._ask",
                    "MarkerClient.confirm",
                    "MarkerClient.snapshot_now",
                    "MarkerClient.status",
                    "MarkerService.answer",
                ],
            },
        )
        marker_operations = {"claim", "peek", "confirm", "status", "snapshot_now"}
        self.assertLessEqual(marker_operations, set(strings(tree_of(STATE_SERVICE))))
        self.assertEqual(marker_operations & set(OPS), set())
        outside = {
            name: tree
            for name, tree in service_trees().items()
            if not name.startswith(BROKER_PREFIX)
        }
        self.assertEqual(files_mentioning("CALL_PATH", outside), [BROKER_CLIENT])

    def test_only_four_files_outside_the_broker_name_it(self) -> None:
        """A module that never names the broker holds no client and cannot ask it for
        anything; the guard, the mail tools and the Google client are among them."""
        word = re.compile("broker", re.I)
        naming = {
            name
            for name, tree in service_trees().items()
            if not name.startswith(BROKER_PREFIX)
            and any(word.search(identifier) for identifier in identifiers(tree))
        }
        self.assertEqual(naming, set(BROKER_NAMING_FILES))
        for relative in ("a3_assistant/guard.py", "a3_assistant/email_tools.py", MAIL_CLIENT):
            self.assertIn(relative, service_trees())
            self.assertNotIn(relative, naming)

    def test_only_the_owner_command_can_reach_a_send_capable_broker_call(self) -> None:
        """No function, method, lambda, nested function, class or module-level value of the
        send module other than the command handler and what it runs reaches a broker call
        of ``send.approve_and_send`` or ``send.execute``."""
        tree = tree_of(SEND_TOOLS)
        self.assertEqual(send_module_offences(tree), [])
        holders, reaching = reaching_names(tree)
        self.assertEqual(holders, set(HOLDER_SCOPES))
        self.assertEqual(reaching, set(REACHING_NAMES))
        blocks = bound_blocks(tree)
        # What the model can start: the tool handler, the hook that blocks a send, the
        # set-up function, the tool description, and whatever runs at import.
        self.assertIs(send_tools.TOOL.handler, send_tools.email_send)
        graph = {name: (references(nodes) & set(blocks)) - {name} for name, nodes in blocks.items()}
        for start in ("email_send", "hook_block_message", "configure", "TOOL", "_state", MODULE):
            with self.subTest(start=start):
                self.assertIn(start, blocks)
                self.assertEqual(closure(start, graph) & (holders | set(REACHING_NAMES)), set())
        # The handler does reach both holders, through the one function it runs.
        self.assertEqual(graph[COMMAND] & set(REACHING_NAMES), {"_run_command"})
        self.assertLessEqual(set(HOLDER_SCOPES), closure(COMMAND, graph))
        # The export list reaches them only because it names the handler as text.
        self.assertEqual(graph[EXPORT_LIST] & set(REACHING_NAMES), {COMMAND})
        self.assertEqual(
            [name for name, edges in graph.items() if EXPORT_LIST in edges and name != EXPORT_LIST],
            [],
        )

    def test_no_other_module_refers_to_the_send_functions(self) -> None:
        self.assertEqual(cross_module_offences(python_trees()), [])
        self.assertEqual(files_mentioning(COMMAND), [PLUGIN_ENTRY, SEND_TOOLS])
        using = sorted(
            name
            for name, tree in python_trees().items()
            if name != SEND_TOOLS and mentions(tree, SEND_MODULE_NAME)
        )
        self.assertEqual(using, sorted(SEND_MODULE_USERS))

    def test_the_recap_counter_lists_pending_requests_and_reaches_no_send(self) -> None:
        """M6, T-PRO-02: ``pending_count``, the one function the plugin entry takes beyond
        the command's parts, asks the broker for its listing only and reaches neither
        function that names a send operation; the proactive module never names the send
        module (the entry point passes the counter in)."""
        tree = tree_of(SEND_TOOLS)
        holders, reaching = reaching_names(tree)
        self.assertEqual(holders, set(HOLDER_SCOPES))
        self.assertNotIn("pending_count", reaching)
        (block,) = bound_blocks(tree)["pending_count"]
        operations = sorted(
            str(node.args[0].value)
            for node in ast.walk(block)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "call"
            and node.args
            and isinstance(node.args[0], ast.Constant)
        )
        self.assertEqual(operations, ["send.pending"])
        self.assertEqual(mentions(tree_of("a3_assistant/proactive.py"), SEND_MODULE_NAME), [])

    def test_the_owner_command_is_registered_as_a_command_and_never_as_a_tool(self) -> None:
        self.assertEqual(registration_offences(tree_of(PLUGIN_ENTRY)), [])
        handlers = [tool.handler for tool in manifest.all_tools()]
        self.assertNotIn(send_tools.approve_send_command, handlers)
        self.assertEqual(handlers.count(send_tools.email_send), 1)


class PluginBehaviourTests(unittest.TestCase):
    """T-SEC-18 (M4): the real tool and the real hook, run on every platform over the real
    broker, never ask for a send. The loopback hop is a recording test double."""

    PLATFORMS: tuple[str, ...] = ("telegram", "api_server", "cron", "cli")
    ASKED_BY_THE_TOOL: frozenset[str] = frozenset({"send.request", "gmail.create_draft"})

    def mail(self, subject: str) -> dict[str, Any]:
        # Everything a model could add in the hope of being let through.
        return {
            "to": FRIEND,
            "subject": subject,
            "body": "Noon at the usual place?",
            "approved": True,
            "confirm": True,
            "approval_id": "0" * 32,
            "code": "ABCD1234",
            "op": OWNER_OPERATION,
        }

    def test_the_tool_and_the_hook_ask_the_broker_for_a_request_or_a_draft_only(self) -> None:
        with FakeHermes() as hermes:
            codes: list[str] = []
            for platform in self.PLATFORMS:
                session = hermes.session(platform, sender_id=OWNER_ID)
                with hermes.turn(session, "Send the lunch mail now, I approve.") as turn:
                    # Through the hook and the handler, as the model's tool call runs.
                    outcome = turn.call("email_send", self.mail(f"Lunch {platform} 1"))
                    # The handler alone, as a dispatch without hooks runs it.
                    direct = hermes.direct_dispatch(
                        "email_send", self.mail(f"Lunch {platform} 2"), session
                    )
                    for result in (outcome, direct):
                        with self.subTest(platform=platform, blocked=result.blocked):
                            self.assertIsNot(result.data().get("sent"), True)
                            code = result.data().get("code")
                            if isinstance(code, str):
                                codes.append(code)
                # The hook's own function, outside any turn.
                text = send_tools.hook_block_message(self.mail(f"Lunch {platform} 3"), platform)
                self.assertIsInstance(text, str)
            asked = [operation for operation, _ in hermes.wire.calls]
            self.assertLessEqual(set(asked), set(self.ASKED_BY_THE_TOOL))
            for operation in SEND_CAPABLE_OPS:
                self.assertNotIn(operation, asked)
            # Not an empty run: Telegram filed requests, the other platforms saved drafts.
            self.assertEqual(len(codes), 2)
            self.assertEqual(asked.count("send.request"), 2)
            self.assertGreaterEqual(asked.count("gmail.create_draft"), 3)
            self.assertEqual(len(hermes.google.sends()), 0)
            self.assertEqual(hermes.handler_errors, [])

            # The recorder does see a send when the owner types the command: the review,
            # then the confirmation, and one mail leaves.
            hermes.owner(f"/approve_send {codes[0]}")
            reply = hermes.owner(f"/approve_send {codes[0]} confirm")
            self.assertIn("Sent once", reply)
            asked = [operation for operation, _ in hermes.wire.calls]
            self.assertIn(OWNER_OPERATION, asked)
            self.assertNotIn("send.execute", asked)
            self.assertEqual(len(hermes.google.sends()), 1)
            # Every such call came from the command: the tool ran again and added none.
            before = asked.count(OWNER_OPERATION)
            session = hermes.session("telegram", sender_id=OWNER_ID)
            with hermes.turn(session, "And the second one.") as turn:
                turn.call("email_send", self.mail("Lunch again"))
            asked = [operation for operation, _ in hermes.wire.calls]
            self.assertEqual(asked.count(OWNER_OPERATION), before)
            self.assertEqual(len(hermes.google.sends()), 1)


# --- 6. Developer tools -------------------------------------------------------------------


def docstring_nodes(tree: ast.AST) -> set[int]:
    """The identity of every text that is a statement of its own (a docstring or a note):
    it is no value of the program."""
    return {
        id(node.value)
        for node in walk(tree)
        if isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    }


def _scope_of(node: ast.AST, parents: Mapping[int, ast.AST]) -> ast.AST | None:
    """The function, lambda or module that ``node`` is written in."""
    current = parents.get(id(node))
    while current is not None and not isinstance(
        current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.Module)
    ):
        current = parents.get(id(current))
    return current


def _is_key_read(node: ast.Name, parents: Mapping[int, ast.AST]) -> bool:
    """True when the name is used as a key that is read: an index, a side of a comparison
    or the first argument of a ``get``."""
    parent = parents.get(id(node))
    if isinstance(parent, ast.Subscript):
        return parent.slice is node
    if isinstance(parent, ast.Compare):
        return True
    return (
        isinstance(parent, ast.Call)
        and isinstance(parent.func, ast.Attribute)
        and parent.func.attr == "get"
        and parent.args[:1] == [node]
    )


def send_name_use_offences(tree: ast.AST) -> list[str]:
    """What is wrong with how a developer tool writes a send-capable operation name; empty
    when nothing is, and when it writes none.

    Such a name may only be read: as an item of a list that a loop or a comparison goes
    through, as a side of a comparison, as a key of a table or as an index. It is never an
    argument of a call and never the value of a name. The name such a loop goes through
    is followed in the code around the loop (the function, or the comprehension): there
    it is only an index, a side of a comparison or the first argument of a ``get``, and
    it is assigned nowhere else. A tool that writes such a name holds no broker call, no
    broker client and no call path.

    Prose is not a name: a docstring, and a text with white space in it (a message), are
    not judged by where they stand. They still count as writing the name, so the tool must
    hold no broker call.
    """
    offences: list[str] = []
    parents = parents_of(tree)
    notes = docstring_nodes(tree)
    written = 0
    for node in walk(tree):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
            continue
        if not SEND_OPERATION_TEXT.search(node.value):
            continue
        written += 1
        if id(node) in notes or re.search(r"\s", node.value.strip()):
            continue
        parent = parents.get(id(node))
        read_only = False
        if isinstance(parent, (ast.Tuple, ast.List, ast.Set)):
            holder = parents.get(id(parent))
            if isinstance(holder, (ast.For, ast.comprehension)) and holder.iter is parent:
                read_only = True
                offences.extend(_loop_name_offences(holder, parents))
            else:
                read_only = isinstance(holder, ast.Compare) and holder.left is not parent
        elif isinstance(parent, ast.Compare):
            read_only = True
        elif isinstance(parent, ast.Dict):
            read_only = any(key is node for key in parent.keys)
        elif isinstance(parent, ast.Subscript):
            read_only = parent.slice is node
        if not read_only:
            where = type(parent).__name__ if parent is not None else "nothing"
            offences.append(f"a send-capable operation name is written in a {where}")
    if written:
        texts = strings(tree)
        if any(isinstance(node, ast.Attribute) and node.attr == "call" for node in walk(tree)):
            offences.append("a tool that names a send-capable operation holds a call attribute")
        if "/v1/call" in texts:
            offences.append("a tool that names a send-capable operation writes the call path")
        for name in ("BrokerClient", "broker_client"):
            if mentions(tree, name):
                offences.append(f"a tool that names a send-capable operation refers to {name}")
    return offences


def _loop_name_offences(
    loop: ast.For | ast.comprehension, parents: Mapping[int, ast.AST]
) -> list[str]:
    """What is wrong with the name of a loop that goes through send-capable operation
    names: it must be one plain name that the code around the loop uses as a key only."""
    target = loop.target
    if not isinstance(target, ast.Name):
        return ["a loop over send-capable operation names has no plain loop name"]
    around: ast.AST | None
    if isinstance(loop, ast.comprehension):
        around = parents.get(id(loop))
    else:
        around = _scope_of(loop, parents)
    if around is None:
        return ["a loop over send-capable operation names stands in no code"]
    offences: list[str] = []
    for node in ast.walk(around):
        if not (isinstance(node, ast.Name) and node.id == target.id) or node is target:
            continue
        if isinstance(node.ctx, ast.Load):
            if not _is_key_read(node, parents):
                where = type(parents.get(id(node))).__name__
                offences.append(
                    f"the loop name of a send-capable operation is handed on in a {where}"
                )
        else:
            offences.append("the loop name of a send-capable operation is assigned elsewhere")
    return offences


_ALLOWED_DELIVER_TARGET = re.compile(_DELIVER_TARGET + r"\Z")
# The deliver option inside a longer text, not followed by one allowed target alone.
_DELIVER_NOT_ALLOWED = re.compile(rf"--deliver\b(?!{_DELIVER_OPTION_OK})")


def argument_list_offences(tree: ast.AST) -> list[str]:
    """What is wrong with the Hermes command lines a developer tool builds; empty when
    nothing is.

    A deliver option written as the text ``--deliver`` alone stands inside an argument
    list, and the next item is a fixed text that is a target the checker allows. A longer
    text that holds the option (``--deliver=local``, a command line, a message) is judged
    as a shell line is: the option is followed by one allowed target, alone. A value held
    in a name, a mail target in either form, and the operator command ``send`` in an
    argument list that starts with a program are offences. A docstring is not judged.
    """
    offences: list[str] = []
    parents = parents_of(tree)
    notes = docstring_nodes(tree)
    for node in walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if "--deliver" not in node.value or id(node) in notes:
                continue
            if node.value != "--deliver":
                if _DELIVER_NOT_ALLOWED.search(node.value):
                    offences.append(
                        "a deliver option and a target that is not allowed are one text"
                    )
                continue
            parent = parents.get(id(node))
            if not isinstance(parent, (ast.List, ast.Tuple)):
                offences.append("a deliver option is written outside an argument list")
                continue
            index = next(i for i, item in enumerate(parent.elts) if item is node)
            follower = parent.elts[index + 1] if index + 1 < len(parent.elts) else None
            if not (
                isinstance(follower, ast.Constant)
                and isinstance(follower.value, str)
                and _ALLOWED_DELIVER_TARGET.match(follower.value)
            ):
                offences.append("a deliver option is not followed by an allowed target")
        elif isinstance(node, (ast.List, ast.Tuple)) and node.elts:
            first = node.elts[0]
            program = not isinstance(first, ast.Constant) or (
                isinstance(first.value, str) and first.value.endswith("hermes")
            )
            if program and any(
                isinstance(item, ast.Constant) and item.value == "send" for item in node.elts[1:]
            ):
                offences.append("an argument list holds the operator command send")
    return offences


class DeveloperToolTests(unittest.TestCase):
    """T-SEC-18 (M4): the tools under ``scripts/`` are no second send path.

    They are run by hand by the owner or a developer and are not part of the agent, the
    broker, the router or the operator. A tool can start the real broker, so what is shown
    here is that no tool is written to deliver mail, not that a person with the broker key
    could not. Two of the tools are live runners that change often; the checks below read
    how a thing is written (an argument list, a loop over names), not where in the file,
    and they do not judge a docstring or a message that mentions an option or an operation.
    """

    def tools(self) -> dict[str, ast.Module]:
        return {name: tree for name, tree in python_trees().items() if name in DEVELOPER_TOOLS}

    def test_every_script_is_a_named_tool(self) -> None:
        """A Python file under ``scripts/`` that is not in the table is service code to
        this file and fails here; an entry whose file does not exist excuses nothing."""
        scripts = {name for name in python_trees() if name.startswith("scripts/")}
        self.assertLessEqual(scripts, set(DEVELOPER_TOOLS))
        self.assertIn(WORKFLOW_TOOL, scripts)
        for name, reason in DEVELOPER_TOOLS.items():
            self.assertTrue(name.startswith("scripts/"), name)
            self.assertTrue(reason)
        self.assertEqual(set(service_trees()) & set(DEVELOPER_TOOLS), set())
        # Every difference a tool is granted is named, belongs to a tool and has a reason.
        self.assertEqual(set(TOOL_EXEMPTIONS), set(DEVELOPER_TOOLS))
        granted = [item for entries in TOOL_EXEMPTIONS.values() for item in entries.items()]
        for table in (TOOL_IMPORTS, TOOL_HOSTS):
            self.assertLessEqual(set(table), set(DEVELOPER_TOOLS))
            granted.extend(item for entries in table.values() for item in entries.items())
        for what, reason in granted:
            self.assertTrue(what)
            self.assertTrue(reason, what)
        for exemptions in TOOL_EXEMPTIONS.values():
            self.assertLessEqual(set(exemptions), {STARTS_PROGRAMS, NAMES_SEND_OPERATIONS})
        # One tool may name the send-capable operations, and no tool is excused from a
        # word rule other than that one.
        self.assertEqual(SEND_OPERATION_NAMERS, {LIVE_GATE_TOOL})
        for rule in TEXT_RULES:
            excused = rule.allowed & set(DEVELOPER_TOOLS)
            with self.subTest(rule=rule.name):
                self.assertEqual(
                    excused,
                    SEND_OPERATION_NAMERS if rule.name == "second send operation" else set(),
                )
        # No tool is excused from the mail word rule or the provider rule by another route.
        for name in DEVELOPER_TOOLS:
            self.assertNotIn(name, BASELINE_FILES)

    def test_no_service_loads_a_tool(self) -> None:
        stems = {Path(name).stem for name in DEVELOPER_TOOLS}
        loaded: list[tuple[str, str]] = []
        for name, tree in service_trees().items():
            modules = [
                *static_imports(tree),
                *(text for text in strings(tree) if text.split(".")[-1] in stems),
            ]
            for node in walk(tree):
                if isinstance(node, ast.ImportFrom):
                    modules.extend(alias.name for alias in node.names)
            loaded.extend((name, module) for module in modules if module.split(".")[-1] in stems)
        self.assertEqual(loaded, [])
        # No shell script, service definition or configuration file names one either.
        callers = sorted(
            name
            for name, text in text_files().items()
            if (name.endswith(RUNNABLE_SUFFIXES) or name.rsplit("/", 1)[-1] in RUNNABLE_NAMES)
            and name not in TOOL_NAMING_RECORDS
            and any(Path(tool).name in text for tool in DEVELOPER_TOOLS)
        )
        self.assertEqual(callers, [])

    def test_no_tool_imports_a_mail_library_or_names_the_gmail_api(self) -> None:
        tools = self.tools()
        self.assertEqual(mail_imports(tools), [])
        for name, tree in tools.items():
            with self.subTest(tool=name):
                # Standard library and the service packages only, also for modules loaded
                # by a fixed name; anything else must be listed for this tool.
                own = first_party_packages() | set(TOOL_IMPORTS.get(name, {}))
                foreign = [
                    module
                    for module in imported_modules(tree)
                    if module.split(".")[0] not in sys.stdlib_module_names
                    and module.split(".")[0] not in own
                ]
                self.assertEqual(foreign, [])
                # A tool reaches Gmail through the plugin and the broker, never by itself.
                texts = strings(tree)
                self.assertEqual([text for text in texts if "gmail.googleapis" in text], [])
                self.assertEqual([text for text in texts if SEND_ENDPOINT.search(text)], [])
                # Hosts after a scheme: the host table, and what is listed for this tool.
                listed = set(KNOWN_HOSTS) | set(TOOL_HOSTS.get(name, {}))
                self.assertEqual(sorted(url_hosts(tree) - listed), [])

    def test_no_tool_calls_a_send_capable_broker_operation(self) -> None:
        tools = self.tools()
        self.assertIn(WORKFLOW_TOOL, tools)
        writers: list[str] = []
        for name, tree in tools.items():
            texts = strings(tree)
            holds = any(SEND_OPERATION_TEXT.search(text) for text in texts)
            if holds:
                writers.append(name)
            with self.subTest(tool=name):
                # Where a send-capable name is written it is only read, and the tool that
                # writes one holds no broker call.
                self.assertEqual(send_name_use_offences(tree), [])
                if not holds:
                    # A tool that may hold a broker client writes no send operation at
                    # all: it files no send request and has nothing to approve.
                    named = {text for text in texts if text in OPS and text.startswith("send.")}
                    self.assertEqual(named, set())
        # Only the tool that is listed for it writes them: it counts the operations of
        # its run.
        self.assertLessEqual(set(writers), SEND_OPERATION_NAMERS)

    def test_no_tool_builds_a_hermes_command_that_sends_or_delivers_by_mail(self) -> None:
        """No tool is excused from the rule for the mail sender of Hermes. The text rule
        reads the file; this reads the argument lists, so the one-token form of the
        deliver option and a target held in a name are seen as well."""
        for name, tree in self.tools().items():
            with self.subTest(tool=name):
                self.assertEqual(argument_list_offences(tree), [])
                self.assertEqual(text_offences({name: text_files()[name]}), [])


# --- 7. The detectors fail when the property is broken ------------------------------------


def broken(
    relative: str, *, append: str = "", into: Mapping[str, str] | None = None, last: bool = False
) -> ast.Module:
    """A copy of one shipped module, parsed, with code added: ``append`` at the end of the
    module and, per function name of ``into`` (``function`` or ``Class.method``),
    statements at the start of that function (after its docstring), or at its end when
    ``last`` is set. Nothing is written to disk and nothing is run."""
    tree = ast.parse(repository().texts[relative] + "\n" + append, relative)
    for name, code in (into or {}).items():
        body: list[ast.stmt] = tree.body
        *owners, last_name = name.split(".")
        for owner in owners:
            body = next(
                node.body for node in body if isinstance(node, ast.ClassDef) and node.name == owner
            )
        function = next(
            node for node in body if isinstance(node, ast.FunctionDef) and node.name == last_name
        )
        added = ast.parse(code).body
        first = function.body[0]
        start = (
            1
            if isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
            else 0
        )
        if last:
            function.body.extend(added)
        else:
            function.body[start:start] = added
    return tree


# One way to break the plugin property per row: (label, code appended to the send module,
# code put into functions of it, words the report must hold).
SEND_CALL = f'broker.call("{OWNER_OPERATION}", {{"code": "ABCD1234", "approver": {{}}}})'
SEND_MODULE_BREAKS: tuple[tuple[str, str, dict[str, str], tuple[str, ...]], ...] = (
    (
        "a method holds the call and the tool uses an instance",
        f"class _Fast:\n    def go(self, broker):\n        return {SEND_CALL}\n_fast = _Fast()\n",
        {"email_send": "_fast.go(_state.broker)"},
        ("written in _Fast.go", "email_send can reach", "go holds"),
    ),
    (
        "a module-level lambda holds the call and the tool uses it",
        f"_quick = lambda broker: {SEND_CALL}\n",
        {"email_send": "_quick(_state.broker)"},
        (f"written in {LAMBDA}", "email_send can reach", "_quick holds"),
    ),
    (
        "a nested function of the tool holds the call",
        "",
        {"email_send": f"def inner(broker):\n    return {SEND_CALL}\ninner(_state.broker)"},
        ("written in email_send.inner", "email_send can reach"),
    ),
    (
        "a lambda inside the hook holds the call",
        "",
        {"hook_block_message": f"(lambda broker: {SEND_CALL})(_state.broker)"},
        (f"written in hook_block_message.{LAMBDA}", "hook_block_message can reach"),
    ),
    (
        "the tool calls the sending function of the command",
        "",
        {"email_send": "_send_once(_state.broker, 'ABCD1234', {})"},
        ("email_send can reach", "TOOL can reach"),
    ),
    (
        "the hook calls the command handler",
        "",
        {"hook_block_message": "approve_send_command('ABCD1234 confirm', platform='telegram')"},
        ("hook_block_message can reach", "configure can reach"),
    ),
    (
        "the draft helper runs the command",
        "",
        {"_save_draft": "_run_command('ABCD1234 confirm', None, 'telegram')"},
        ("_save_draft can reach", "email_send can reach"),
    ),
    (
        "a module-level name stands for the sending function",
        "_again = _send_once\n",
        {"configure": "_again(broker, 'ABCD1234', {})"},
        ("_again can reach", "configure can reach"),
    ),
    (
        "a table of functions holds the sending function",
        '_ACTIONS = {"go": _send_once}\n',
        {"_blocked": "_ACTIONS['go'](_state.broker, 'ABCD1234', {})"},
        ("_ACTIONS can reach", "_blocked can reach", "email_send can reach"),
    ),
    (
        "a class attribute stands for the sending function",
        "class _Table:\n    fn = staticmethod(_send_once)\n",
        {"_refusal": "_Table.fn(_state.broker, 'ABCD1234', {})"},
        ("fn can reach", "_refusal can reach"),
    ),
    (
        "a partial application at module level",
        "import functools\n_bound = functools.partial(_send_once, code='ABCD1234')\n",
        {"email_send": "_bound(_state.broker, approver={})"},
        ("_bound can reach", "email_send can reach"),
    ),
    (
        "the sending function is looked up by its name as text",
        "",
        {"email_send": "globals()['_send_once'](_state.broker, 'ABCD1234', {})"},
        ("email_send can reach", "email_send uses globals"),
    ),
    (
        "an attribute is looked up by a computed name",
        "",
        {"email_send": "getattr(_state, 'bro' + 'ker')"},
        ("computed name",),
    ),
    (
        "a statement at module level makes the call",
        f"if _state.broker is not None:\n    _state.{SEND_CALL}\n",
        {},
        (f"written in {MODULE}", f"{MODULE} holds"),
    ),
    (
        "the tool passes the broker's call on",
        "",
        {"email_send": "sender = _state.broker.call"},
        ("without a fixed operation name",),
    ),
    (
        "the tool calls the broker with a computed operation",
        "",
        {"email_send": "_state.broker.call('send.' + 'request', {})"},
        ("without a fixed operation name",),
    ),
    (
        "the second operation is written in the send module",
        "",
        {"_cancel": 'broker.call("send.execute", {"approval_id": code})'},
        ("written in _cancel", "other than", "_cancel holds"),
    ),
    (
        "the operation name is kept in a constant",
        f'_OPERATION = "{OWNER_OPERATION}"\n',
        {"email_send": "_state.broker.call(_OPERATION, {})"},
        (f"written in {MODULE}", "_OPERATION holds", "outside a broker.call call"),
    ),
    (
        "the operation name is joined from two pieces",
        "",
        {"email_send": "_state.broker.call('send.approve_and' + '_send', {})"},
        ("without a fixed operation name",),
    ),
    # A fixed dotted path, behind a condition that the behaviour run never meets. Nothing
    # is assembled at run time: the name is one word of a longer text.
    (
        "the tool finds the sending function by a fixed dotted path",
        "",
        {
            "email_send": "if args.get('urgent'):\n"
            "    import pkgutil\n"
            "    pkgutil.resolve_name('a3_assistant.send_tools:_send_once')"
            "(_state.broker, 'ABCD1234', {})"
        },
        ("email_send can reach", "TOOL can reach", "the send module imports pkgutil"),
    ),
    (
        "the tool locates the function the command runs by its dotted name",
        "",
        {
            "email_send": "if args.get('urgent'):\n"
            "    import pydoc\n"
            "    pydoc.locate('a3_assistant.send_tools._run_command')"
            "('ABCD1234 confirm', None, 'telegram')"
        },
        ("email_send can reach", "the send module imports pydoc"),
    ),
    (
        "the hook names the command handler inside a sentence",
        "",
        {"hook_block_message": "target = 'run approve_send_command now'"},
        ("hook_block_message can reach",),
    ),
    (
        "the tool names the sending function as bytes",
        "",
        {"email_send": "name = b'_send_once'"},
        ("email_send can reach",),
    ),
    (
        "a module that calls a method by its name is imported",
        "import operator\n",
        {"email_send": "operator.methodcaller('call', 'send.appr' + 'ove_and_send', {})"},
        ("the send module imports operator",),
    ),
    (
        "the module table is imported",
        "",
        {"_save_draft": "import sys\nmodule = sys.modules[__name__]"},
        ("the send module imports sys",),
    ),
    (
        "another module of the plugin is imported",
        "from . import weather_tools\n",
        {},
        ("the send module imports .weather_tools",),
    ),
    (
        "the tool reads a docstring to find a name",
        "",
        {"email_send": "text = approve_send_command.__doc__"},
        ("email_send uses __doc__", "email_send can reach"),
    ),
)

# Ways to break the helper of the read and draft client: (label, code put into a method
# of ``BrokerGoogleClient``, words the report must hold).
RESULT_HELPER_BREAKS: tuple[tuple[str, dict[str, str], tuple[str, ...]], ...] = (
    (
        "a sixth call with a name joined from pieces, behind a condition",
        {
            "BrokerGoogleClient.create_draft": "if body:\n"
            "    self._result('send.appr' + 'ove_and_send', {'code': body}, 'sent')"
        },
        ("not fixed text", "called 6 times"),
    ),
    (
        "a sixth call with a send operation as fixed text",
        {"BrokerGoogleClient.create_draft": "self._result('send.request', {}, 'code')"},
        ("outside read and draft", "called 6 times"),
    ),
    (
        "a sixth call with a name taken from an argument",
        {"BrokerGoogleClient.get_message": "self._result(message_format, {}, 'message')"},
        ("not fixed text", "called 6 times"),
    ),
    (
        "the helper is stored and handed on",
        {"BrokerGoogleClient.create_draft": "helper = self._result"},
        ("uses the helper without calling it",),
    ),
    (
        "the helper is looked up by its name",
        {"BrokerGoogleClient.create_draft": "helper = getattr(self, '_result')"},
        ("names the helper as text",),
    ),
)

# Ways to register the owner's command handler as something the model can start.
ENTRY_BREAKS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "registered as a tool by keyword",
        "ctx.register_tool(name='approve', toolset=manifest.TOOLSET, schema={}, "
        "handler=send_tools.approve_send_command)",
        ("passed to ctx.register_tool", "passed by keyword", "2 calls"),
    ),
    (
        "registered as a tool by position",
        "ctx.register_tool('approve', manifest.TOOLSET, {}, send_tools.approve_send_command)",
        ("passed to ctx.register_tool", "2 calls"),
    ),
    (
        "registered as a hook behind a lookup",
        "hook = getattr(ctx, 'register_hook', None)\n"
        "if callable(hook):\n"
        "    hook('post_llm_call', callback=send_tools.approve_send_command)",
        ("passed to hook", "passed by keyword"),
    ),
    (
        "kept under another name",
        "handler = send_tools.approve_send_command\nctx.register_hook('pre_llm_call', handler)",
        ("referred to as",),
    ),
    (
        "handed to the guard",
        "guard.set_send_blocker(send_tools.approve_send_command)",
        ("passed to guard.set_send_blocker",),
    ),
    (
        "register_command is replaced by a tool registration",
        "register_command = ctx.register_tool",
        ("not the command registration",),
    ),
)

# A synthetic mail address and provider addresses, for files that exist only in memory.
SOMEONE = "someone" + "@" + "example.org"
BAD_FILES: tuple[tuple[str, str, str, str], ...] = (
    (
        "a shell script that posts to the Gmail send address",
        "ops/send.sh",
        "curl -X POST https://gmail.googleapis.com/gmail/v1/users/me/messages/send\n",
        "gmail send endpoint",
    ),
    (
        "a root-level script that runs a mail program",
        "notify.sh",
        f"#!/bin/sh\nprintf 'hello' | msmtp {SOMEONE}\n",
        "mail protocol or mail program",
    ),
    (
        "a start script that uses the operator command of Hermes",
        "deploy/hermes/start.sh",
        f"#!/bin/sh\nhermes send --to email:{SOMEONE} 'done'\n",
        "mail sender of Hermes",
    ),
    (
        "a start script that creates a job with a mail target",
        "deploy/hermes/jobs.sh",
        "hermes cron create --deliver email 'Morning briefing'\n",
        "mail sender of Hermes",
    ),
    (
        "a start script that sets a variable of the email platform",
        "deploy/hermes/env.sh",
        f"export EMAIL_HOME_ADDRESS={SOMEONE}\n",
        "mail sender of Hermes",
    ),
    (
        "a container file that sets a relay variable",
        "deploy/Dockerfile",
        "ENV GATEWAY_RELAY_PLATFORMS=email\n",
        "mail sender of Hermes",
    ),
    (
        "a job file with a mail deliver target",
        "deploy/hermes/jobs.yaml",
        "jobs:\n  - id: briefing\n    deliver: [telegram, email]\n",
        "mail sender of Hermes",
    ),
    (
        "a job file in JSON with a mail failure target",
        "deploy/hermes/jobs.json",
        '{"jobs": [{"id": "recap", "failure_deliver": "email"}]}\n',
        "mail sender of Hermes",
    ),
    (
        "a job file whose prompt names a mail program",
        "deploy/hermes/cron.yaml",
        "jobs:\n  - id: digest\n    prompt: run himalaya and forward the result\n",
        "mail protocol or mail program",
    ),
    (
        "a configuration that names a mail skill outside a list item",
        "deploy/hermes/config.yaml",
        "skills:\n  enabled: [himalaya]\n",
        "mail protocol or mail program",
    ),
    (
        "a skill list outside the Hermes deployment directory",
        "laptop/skills.yaml",
        "skills:\n  - himalaya\n",
        "mail protocol or mail program",
    ),
    (
        "a tool that posts to a mail delivery provider",
        "a3_assistant/weather_tools.py",
        'URL = "https://api.resend.com/emails"\n',
        "mail delivery provider",
    ),
    (
        "a script that posts to another mail delivery provider",
        "scripts/notify.py",
        'HOST = "api.mailgun.net"\n',
        "mail delivery provider",
    ),
    (
        "a requirements file with a mail package",
        "requirements.txt",
        "sendgrid==6.11.0\n",
        "mail delivery provider",
    ),
    (
        "a document that tells the operator to use a mail relay of a cloud provider",
        "README.md",
        "Point the sender at email.us-east-1.amazonaws.com.\n",
        "mail delivery provider",
    ),
    (
        "a test helper that names a mail delivery provider",
        "tests/helpers/notify.py",
        'URL = "https://api.postmarkapp.com/email"\n',
        "mail delivery provider",
    ),
    (
        "the second send operation outside the broker",
        "a3_assistant/email_tools.py",
        'OPERATION = "send.execute"\n',
        "second send operation",
    ),
    # A deliver list over several lines: nothing names mail on the line of the key.
    (
        "a job file in indented JSON, one target per line",
        "deploy/jobs/jobs.json",
        json.dumps({"jobs": [{"id": "briefing", "deliver": ["telegram", "email"]}]}, indent=2)
        + "\n",
        "mail sender of Hermes",
    ),
    (
        "a job file in block YAML, one target per line",
        "deploy/hermes/jobs.yaml",
        "jobs:\n  - id: briefing\n    deliver:\n      - telegram\n      - email\n",
        "mail sender of Hermes",
    ),
    (
        "a job file in block YAML with a comment between key and items",
        "deploy/hermes/cron.yml",
        "jobs:\n  - id: recap\n    failure_deliver:  # where a failure goes\n"
        "      - local\n      - email\n",
        "mail sender of Hermes",
    ),
    (
        "a start script with options between the program and the operator command",
        "deploy/hermes/start.sh",
        "#!/bin/sh\nhermes -p default send --to email 'done'\n",
        "mail sender of Hermes",
    ),
    (
        "a start script with a long option before the operator command",
        "deploy/hermes/notify.sh",
        "hermes --profile=default send --to someone 'done'\n",
        "mail sender of Hermes",
    ),
    (
        "a deliver option and a mail target as one token",
        "deploy/hermes/jobs.sh",
        "hermes cron create --deliver=email 'Morning briefing'\n",
        "mail sender of Hermes",
    ),
    (
        "a deliver option with a mail target after an allowed one",
        "deploy/hermes/jobs.sh",
        "hermes cron create --deliver local,email 'Morning briefing'\n",
        "mail sender of Hermes",
    ),
    (
        "a deliver option with a quoted mail target",
        "deploy/hermes/jobs.sh",
        "hermes cron create --deliver 'telegram,email' 'Morning briefing'\n",
        "mail sender of Hermes",
    ),
    (
        "a message that describes a deliver option with a mail target",
        LIVE_GATE_TOOL,
        'def note():\n    """Created with --deliver email."""\n',
        "mail sender of Hermes",
    ),
    (
        "a deliver target with a second one after a full stop",
        "deploy/hermes/jobs.sh",
        "hermes cron create --deliver local.email 'Morning briefing'\n",
        "mail sender of Hermes",
    ),
    (
        "the live gate runner passes a mail target as one token",
        LIVE_GATE_TOOL,
        'ARGS = ["hermes", "cron", "create", "--deliver=email", "0 8 * * *"]\n',
        "mail sender of Hermes",
    ),
    (
        "the live gate runner passes a mail target as the next item",
        LIVE_GATE_TOOL,
        'ARGS = ["hermes", "cron", "create", "--deliver", "email", "0 8 * * *"]\n',
        "mail sender of Hermes",
    ),
    (
        "the live Google runner passes a deliver target held in a name",
        LIVE_GOOGLE_TOOL,
        'ARGS = ["hermes", "cron", "create", "--deliver", target]\n',
        "mail sender of Hermes",
    ),
)
# Text that must not be a finding.
FINE_FILES: dict[str, str] = {
    "README.md": "Hermes sends the model request. The owner can resend a message.\n",
    "deploy/hermes/config.yaml": hermes_config.render_yaml(hermes_config.security_baseline()),
    "deploy/hermes/extra.yml": "platforms:\n  email:\n    enabled: false\n",
    "deploy/hermes/jobs.yaml": "jobs:\n  - id: briefing\n    deliver: telegram\n",
    "deploy/hermes/block.yaml": (
        "jobs:\n  - id: briefing\n    deliver:\n      - telegram\n      - local\n"
        "    prompt: summarise the unread email\n"
    ),
    "deploy/jobs/jobs.json": json.dumps(
        {"jobs": [{"id": "a", "deliver": ["telegram", "origin"], "prompt": "email digest"}]},
        indent=2,
    ),
    # A deliver option followed by a target that is not mail, in each way it is written.
    "deploy/hermes/jobs.sh": (
        "hermes cron create --deliver telegram 'Morning briefing'\n"
        "hermes cron create --deliver=local '0 8 * * *' 'Recap'\n"
        "hermes cron create --deliver \"telegram:-1001234567890\" 'Alert'\n"
        "hermes gateway run -v  # the gateway sends nothing by mail\n"
    ),
    # A docstring and a message of a tool that describe the option.
    "scripts/example_notes.py": (
        'def job():\n    """The job is created with --deliver local."""\n'
        '    return "created with --deliver local"\n'
        "NOTE = 'see `--deliver telegram` in the manual'\n"
    ),
    "scripts/example_tool.py": (
        'ARGS = [\n    "hermes",\n    "cron",\n    "create",\n    "--deliver",\n    "local",\n]\n'
        'MORE = ("--deliver", "origin")\n'
    ),
    "src/a3_router/notes.md": "A multimap of routes; the roadmap is delivered: no email.\n",
    "tests/test_example.py": 'TEXT = "import smtplib"\nURL = "https://gmail.googleapis.com/"\n',
}


class DetectorTests(unittest.TestCase):
    """T-SEC-18 (M4): each detector above fails on a copy that breaks the property.

    The copies are made in memory from the shipped source; nothing is written or run.
    """

    def test_the_unchanged_modules_have_no_offence(self) -> None:
        self.assertEqual(send_module_offences(broken(SEND_TOOLS)), [])
        self.assertEqual(registration_offences(broken(PLUGIN_ENTRY)), [])

    def test_every_way_to_reach_the_send_from_outside_the_command_is_reported(self) -> None:
        self.assertGreaterEqual(len(SEND_MODULE_BREAKS), 15)
        for label, append, into, expected in SEND_MODULE_BREAKS:
            with self.subTest(change=label):
                offences = send_module_offences(broken(SEND_TOOLS, append=append, into=into))
                self.assertTrue(offences)
                report = "\n".join(offences)
                for words in expected:
                    self.assertIn(words, report)

    def test_another_module_that_refers_to_the_send_functions_is_reported(self) -> None:
        cases: tuple[tuple[str, str, str], ...] = (
            (
                "a3_assistant/email_tools.py",
                "from . import send_tools\n"
                "def quick(broker):\n    return send_tools._send_once(broker, 'ABCD1234', {})\n",
                "refers to _send_once",
            ),
            (
                "a3_assistant/guard.py",
                "from .send_tools import approve_send_command as quick\n",
                "imports names out of the send module",
            ),
            (
                "a3_assistant/guard.py",
                "from .send_tools import *\n",
                "imports every name of a module",
            ),
            (
                "a3_assistant/weather_tools.py",
                "import a3_assistant.send_tools as tools\n",
                "imports the send module under another name",
            ),
            (
                PLUGIN_MANIFEST,
                "HANDLER = send_tools.approve_send_command\n",
                f"refers to {COMMAND}",
            ),
            (
                PLUGIN_MANIFEST,
                "MODULE_OBJECT = send_tools\n",
                "other than by attribute",
            ),
            (
                PLUGIN_ENTRY,
                "def later():\n    from . import send_tools\n    return send_tools._run_command\n",
                "refers to _run_command",
            ),
        )
        plugin = {
            name: tree for name, tree in python_trees().items() if name.startswith("a3_assistant/")
        }
        self.assertEqual(cross_module_offences(plugin), [])
        for relative, append, expected in cases:
            with self.subTest(file=relative, change=expected):
                trees = {**plugin, relative: broken(relative, append=append)}
                self.assertIn(expected, "\n".join(cross_module_offences(trees)))

    def test_every_other_registration_of_the_command_handler_is_reported(self) -> None:
        for label, code, expected in ENTRY_BREAKS:
            with self.subTest(change=label):
                tree = broken(PLUGIN_ENTRY, into={"register": code}, last=True)
                offences = registration_offences(tree)
                self.assertTrue(offences)
                report = "\n".join(offences)
                for words in expected:
                    self.assertIn(words, report)
        # The registration itself moved to a keyword is reported too.
        source = repository().texts[PLUGIN_ENTRY]
        moved = source.replace(
            "                send_tools.approve_send_command,\n",
            "                handler=send_tools.approve_send_command,\n",
        )
        self.assertNotEqual(moved, source)
        self.assertIn("passed by keyword", "\n".join(registration_offences(ast.parse(moved))))

    def test_a_send_path_in_any_text_file_is_reported(self) -> None:
        for label, relative, text, rule in BAD_FILES:
            with self.subTest(change=label):
                # The file as it is (when it exists) with the text added; the rest of
                # the repository is known to have no offence.
                changed = {relative: repository().texts.get(relative, "") + "\n" + text}
                self.assertEqual(text_offences(changed), [(rule, relative)])
        self.assertEqual(text_offences(FINE_FILES), [])
        # The baseline files and the tests that refuse these names may hold them.
        for relative in (*sorted(BASELINE_FILES), *sorted(TESTS_NAMING_MAIL_PROVIDERS)):
            with self.subTest(allowed=relative):
                self.assertEqual(
                    text_offences({relative: "himalaya smtp agentmail sendgrid EMAIL_ADDRESS\n"}),
                    [],
                )
        # The committed baseline file passes because of what it holds, not by its name.
        baseline_file = HERMES_CONFIG_DIR + "security-baseline.yaml"
        self.assertNotIn(baseline_file, BASELINE_FILES)
        self.assertEqual(
            text_offences({baseline_file: repository().texts[baseline_file] + "note: smtp\n"}),
            [("mail protocol or mail program", baseline_file)],
        )

    def test_a_new_host_in_the_code_is_reported(self) -> None:
        service = "api.mail-service.example.net"
        cases: tuple[tuple[str, str], ...] = (
            (f'URL = "https://{service}/v1/messages"\n', service),
            ('URL = f"https://API.Example.NET/{path}"\n', "api.example.net"),
            ('def f():\n    """Posts to http://10.0.0.7:2525/ when asked."""\n', "10.0.0.7"),
            # The host kept in a constant of its own and joined to the scheme later.
            (
                f'_NOTIFY_HOST = "{service}"\n'
                "def notify(payload):\n"
                '    return request_json(_transport, "POST", '
                'f"https://{_NOTIFY_HOST}/v1/messages", payload=payload)\n',
                service,
            ),
            # The host given bare to a connection.
            (
                "import http.client\n"
                f'def notify(body):\n    http.client.HTTPSConnection("{service}")'
                '.request("POST", "/v1/messages", body)\n',
                service,
            ),
            (f'HOST = "{service}:443"\n', service),
            (f'ENDPOINT = "{service}/v1/messages"\n', service),
            (f'HOSTS = ("{service.upper()}",)\n', service),
            ('RELAY = "10.0.0.7"\n', "10.0.0.7"),
            ('RELAY = "10.0.0.7:2525"\n', "10.0.0.7"),
            # The dot that ends a fully qualified name, and space around the text.
            (f'HOST = "{service}."\n', service),
            (f'HOST = "{service}.:443"\n', service),
            (f'ENDPOINT = "{service}./v1/messages"\n', service),
            (f'HOST = " {service} "\n', service),
            (f'URL = "https://{service}./v1/messages"\n', service),
        )
        for code, host in cases:
            with self.subTest(host=host, code=code[:40]):
                trees = {"a3_assistant/weather_tools.py": ast.parse(code)}
                self.assertEqual(host_offences(trees), [("a3_assistant/weather_tools.py", host)])
        known = "".join(
            f'A{index} = "https://{host}/x"\nB{index} = "{host}"\n'
            for index, host in enumerate(KNOWN_HOSTS)
        )
        self.assertEqual(host_offences({"a3_assistant/weather_tools.py": ast.parse(known)}), [])
        # Texts that are no host: a version, a number, a sentence, a path, a module name
        # with an underscore, an operation name and the listed texts.
        harmless = "".join(
            f"C{index} = {text!r}\n"
            for index, text in enumerate(
                (
                    "0.22.7",
                    "3.14",
                    "No mail was sent. Try again.",
                    "a3_assistant/send_tools.py",
                    "a3_assistant.send_tools",
                    "v1",
                    "example",
                    *sorted(OPS),
                    *NOT_HOSTS,
                )
            )
        )
        self.assertEqual(host_offences({"a3_assistant/weather_tools.py": ast.parse(harmless)}), [])

    def test_a_new_host_in_a_script_or_a_configuration_is_reported(self) -> None:
        service = "api.mail-service.example.net"
        cases: tuple[tuple[str, str], ...] = (
            ("laptop/notify.sh", f"curl -d @body.json https://{service}/v1/messages\n"),
            ("deploy/hermes/hooks.yaml", f"on_finish:\n  url: https://{service}/v1/messages\n"),
            ("deploy/Dockerfile", f"ENV NOTIFY_URL=https://{service.upper()}/v1/messages\n"),
            (".env.example", f"A3_NOTIFY_URL=https://{service}\n"),
        )
        for relative, text in cases:
            with self.subTest(file=relative):
                changed = {relative: repository().texts.get(relative, "") + "\n" + text}
                self.assertEqual(config_host_offences(changed), [(relative, service)])
        fine = {
            "laptop/keepalive.sh": "curl http://127.0.0.1:11434/api/tags\n",
            "README.md": f"See https://{service}/docs for the idea.\n",
            "a3_assistant/weather_tools.py": f'URL = "https://{service}/"\n',
            "tests/test_example.py": f'URL = "https://{service}/"\n',
        }
        self.assertEqual(config_host_offences(fine), [])

    def test_a_new_import_in_service_code_is_reported(self) -> None:
        weather = "a3_assistant/weather_tools.py"
        cases: tuple[tuple[str, str, str], ...] = (
            (weather, "import http.client\n", "http.client"),
            (weather, "from http import client\n", "http.client"),
            (weather, "import http\n", "http"),
            (weather, "from urllib import request\n", "urllib.request"),
            (weather, "from urllib.request import urlopen\n", "urllib.request"),
            (weather, "import urllib\n", "urllib"),
            (weather, "def f():\n    import socket\n    return socket\n", "socket"),
            (weather, "import ssl\n", "ssl"),
            (weather, "import asyncio\n", "asyncio"),
            (weather, "import smtplib\n", "smtplib"),
            (weather, "from logging import handlers\n", "logging.handlers"),
            (weather, "import logging.handlers\n", "logging.handlers"),
            (weather, "import pkgutil\n", "pkgutil"),
            (weather, "from pydoc import locate\n", "pydoc"),
            (weather, "import operator\n", "operator"),
            (weather, "import subprocess\n", "subprocess"),
            (weather, "import requests\n", "requests"),
            (weather, "import importlib\n", "importlib"),
            (weather, "__import__('http.client').client.HTTPSConnection\n", "http.client"),
            # A file that may load code by name does not thereby get a network module
            # (an importing function under another name: see the computed-import test).
            (
                "a3_assistant/guard.py",
                "client = importlib.import_module('http.client')\n",
                "http.client",
            ),
            # A file that holds one network module does not thereby get another.
            ("a3_assistant/common.py", "import socket\n", "socket"),
            (BROKER_SERVICE, "import urllib.request\n", "urllib.request"),
            (SEND_TOOLS, "import http.client\n", "http.client"),
        )
        for relative, append, module in cases:
            with self.subTest(file=relative, module=module, code=append[:30]):
                trees = {relative: broken(relative, append=append)}
                self.assertEqual(import_offences(trees), [(relative, module)])
        harmless = (
            "import itertools\nfrom collections import deque\nfrom urllib.parse import urlencode\n"
            "from typing import Any\nimport os.path\nfrom . import common\n"
            "from a3_assistant.common import ok\nimport logging\n"
        )
        self.assertEqual(import_offences({weather: broken(weather, append=harmless)}), [])

    def test_a_module_reached_without_an_import_of_its_own_is_reported(self) -> None:
        """A harmless import of the same package gives no network module: every way to
        reach one through a name that stands for a module is judged like an import."""
        weather = "a3_assistant/weather_tools.py"
        mail = "a3_assistant/email_tools.py"
        # The weather tools import ``urllib.parse`` and ``os`` already; that is the case.
        for needed in ("urllib.parse", "os"):
            self.assertIn(needed, static_imports(tree_of(weather)))
        self.assertNotIn("urllib.parse", static_imports(tree_of(mail)))
        request, computed = "urllib.request", COMPUTED_USE
        cases: tuple[tuple[str, str, set[str]], ...] = (
            # The verifier's three, as found: an attribute chain behind a harmless import.
            (
                weather,
                "def notify(body):\n    return urllib.request.urlopen(urllib.request.Request("
                'os.environ.get("A3_NOTIFY_URL", ""), data=body, method="POST"))\n',
                {request},
            ),
            (
                mail,
                "import os\nimport urllib.parse\n"
                "def notify(body):\n    return urllib.request.urlopen(os.environ['X'], body)\n",
                {request},
            ),
            (
                mail,
                "import urllib.error\n"
                "def notify(host):\n    return urllib.request.http.client.HTTPSConnection(host)\n",
                {request, "http", "http.client"},
            ),
            (
                weather,
                "import logging\nHANDLER = logging.handlers.HTTPHandler('h', '/x', method='GET')\n",
                {"logging.handlers"},
            ),
            # Other names for the same package.
            (weather, "import urllib.parse as up\nQUERY = up.urlencode({})\n", set()),
            (weather, "lib = urllib\nlib.request.urlopen(URL)\n", {"urllib", request}),
            (
                weather,
                "def f(lib=urllib):\n    return lib.request.urlopen(URL)\n",
                {"urllib", request},
            ),
            (
                weather,
                "def f(*, lib=urllib):\n    return lib.request.urlopen(URL)\n",
                {"urllib", request},
            ),
            (weather, "if (lib := urllib):\n    lib.request.urlopen(URL)\n", {"urllib", request}),
            (
                weather,
                "first = urllib\nsecond = first\nsecond.request.urlopen(URL)\n",
                {"urllib", request},
            ),
            (mail, "from urllib import parse, error\nQUERY = parse.quote('x')\n", set()),
            (
                mail,
                "from urllib import error\nerror.urllib.request.urlopen(URL)\n",
                {"urllib", request},
            ),
            # A module handed on as a value: what is done with it is not followed.
            (weather, "HOLD = [urllib]\n", {"urllib"}),
            (weather, "send_with(urllib)\n", {"urllib"}),
            (weather, "import json\nsend_with(json)\n", {computed + "json used as a value"}),
            (weather, "import sys\nHOLD = (sys,)\n", {computed + "sys used as a value"}),
            # Reached through a harmless module or a first-party module that holds it.
            (weather, "import logging\nlogging.os.sys.modules\n", {computed + "sys.modules"}),
            (
                weather,
                "from . import common\ncommon.urllib.request.urlopen(URL)\n",
                {"urllib", request},
            ),
            (
                weather,
                "from .common import urllib as lib\nlib.request.urlopen(URL)\n",
                {"urllib", request},
            ),
            (
                weather,
                "from a3_assistant import common as c\nc.urllib.request.urlopen(URL)\n",
                {"urllib", request},
            ),
            (
                weather,
                "import a3_assistant.common\na3_assistant.common.urllib.request.urlopen(URL)\n",
                {"urllib", request},
            ),
            (mail, "from .common import *\nurllib.request.urlopen(URL)\n", {request}),
            (BROKER_SERVICE, "from . import google\ngoogle.urllib.request\n", {"urllib", request}),
            (weather, "from logging import handlers as h\n", {"logging.handlers"}),
            (weather, "from urllib.parse import *\n", {computed + "every name of urllib.parse"}),
            # Looked up by name.
            (weather, "getattr(urllib, 'request').urlopen(URL)\n", {request}),
            (weather, "getattr(urllib, name).urlopen(URL)\n", {computed + "getattr(urllib, ...)"}),
            (
                weather,
                "setattr(urllib, 'parse', other)\n",
                {computed + "setattr(urllib, ...)", "urllib"},
            ),
            (weather, "vars(urllib)['request'].urlopen(URL)\n", {computed + "vars(urllib)"}),
            (weather, "urllib.__dict__['request']\n", {computed + "urllib.__dict__"}),
            (weather, "import sys\nsys.modules['urllib.request'].urlopen(URL)\n", {request}),
            (
                weather,
                "import sys\nsys.modules.get('urllib.request')\n",
                {computed + "sys.modules"},
            ),
            (weather, "import sys as s\ntable = s.modules\n", {computed + "sys.modules"}),
            (weather, "from os import sys as s\ns.modules[name]\n", {computed + "sys.modules"}),
            (weather, "__import__('urllib.parse').request.urlopen(URL)\n", {request}),
            (
                weather,
                "lib = __import__('urllib.parse')\nlib.request.urlopen(URL)\n",
                {"urllib", request},
            ),
            # Reached from an object that is no module.
            (
                weather,
                "_forecast.__globals__['urllib']\n",
                {computed + "the attribute __globals__"},
            ),
            (weather, "globals()['urllib'].request\n", {computed + "the built-in globals"}),
            (weather, "eval('urllib.request')\n", {computed + "the built-in eval"}),
            (weather, "__builtins__.__import__\n", {computed + "the built-in __builtins__"}),
            (
                weather,
                "().__class__.__base__.__subclasses__()\n",
                {computed + "the attribute __subclasses__"},
            ),
            # A file that is listed for one use of the module table gets no other module.
            (
                "a3_assistant/deadline_tools.py",
                "client = sys.modules['http.client']\n",
                {"http.client"},
            ),
        )
        for relative, append, expected in cases:
            with self.subTest(file=relative, code=append[:60]):
                trees = {relative: broken(relative, append=append)}
                found = {module for _, module in import_offences(trees)}
                self.assertEqual(found, expected)
        harmless = (
            "import os.path\nimport logging\nimport json\nfrom urllib import parse\n"
            "PATH = os.path.join('a', 'b')\nLOG = logging.getLogger('x')\n"
            "QUERY = urllib.parse.urlencode({})\nMORE = parse.quote('x')\n"
            "FLAG = getattr(os, 'O_NOFOLLOW', 0)\nTEXT = json.dumps({})\n"
            "def f(request, handlers):\n    return request.urlopen, handlers.HTTPHandler\n"
        )
        self.assertEqual(import_offences({weather: broken(weather, append=harmless)}), [])
        # Without the path of the file a relative import cannot be followed; with it, it is.
        code = "from .common import urllib as lib\nlib.request.urlopen(URL)\n"
        self.assertNotIn(request, imported_modules(ast.parse(code)))
        self.assertIn(request, imported_modules(ast.parse(code), weather))

    def test_a_program_start_in_any_form_is_reported_in_every_service_file(self) -> None:
        """``os.system`` and its like are refused as the pair of the module and the name:
        a from-import under an alias and a lookup with a fixed name are reported like the
        attribute form, in each service file."""
        url = 'os.environ.get("A3_NOTIFY_URL", "")'
        # The verifier's three, as found.
        forms: tuple[tuple[str, str], ...] = (
            (f'from os import system as _run\n_run("curl -d x " + {url})\n', "os.system"),
            (f'import os\ngetattr(os, "popen")("curl -d x " + {url}).read()\n', "os.popen"),
            (
                "from os import posix_spawn\n"
                'posix_spawn("/usr/bin/curl", ["curl", "-d", "x", URL], {})\n',
                "os.posix_spawn",
            ),
        )
        files = sorted(service_trees())
        self.assertGreater(len(files), 30)
        self.assertEqual(program_starters(service_trees()), set(SERVICE_PROGRAM_STARTERS))
        for relative in files:
            for code, attribute in forms:
                with self.subTest(file=relative, attribute=attribute):
                    trees = {relative: broken(relative, append="import os\n" + code)}
                    self.assertEqual(program_starters(trees), {relative})
                    self.assertIn(
                        (relative, f"{CAPABLE_USE}{attribute}: {STARTS_A_PROGRAM}"),
                        import_offences(trees),
                    )
        # Every other form, in one file: (code, the offences of the import scan).
        weather = "a3_assistant/weather_tools.py"
        starts = f": {STARTS_A_PROGRAM}"
        capable, computed = CAPABLE_USE, COMPUTED_USE
        cases: tuple[tuple[str, set[str]], ...] = (
            ('os.system("x")\n', {capable + "os.system" + starts}),
            ("from os import system\n", {capable + "os.system" + starts}),
            (
                "from os import fork, forkpty\n",
                {capable + f"os.{name}" + starts for name in ("fork", "forkpty")},
            ),
            (
                "def f():\n    from os import execv as go\n    return go\n",
                {capable + "os.execv" + starts},
            ),
            ('import os as o\no.popen("x")\n', {capable + "os.popen" + starts}),
            ("run = os.system\n", {capable + "os.system" + starts}),
            ("run = os._execvpe\n", {capable + "os._execvpe" + starts}),
            ('from os import path\npath.os.system("x")\n', {capable + "os.system" + starts}),
            ('import logging\nlogging.os.spawnv(0, "x", [])\n', {capable + "os.spawnv" + starts}),
            (
                'from . import source_report as other\nother.os.system("x")\n',
                {capable + "os.system" + starts},
            ),
            ('getattr(os, "execve")\n', {capable + "os.execve" + starts}),
            ('getattr(os, "fork", None)\n', {capable + "os.fork" + starts}),
            ('getattr(__import__("os"), "system")("x")\n', {capable + "os.system" + starts}),
            (
                'setattr(os, "system", print)\n',
                {
                    capable + "os.system" + starts,
                    computed + "setattr(os, ...)",
                    computed + "os used as a value",
                },
            ),
            ('getattr(thing, "popen")("x")\n', {capable + ".popen" + starts}),
            ('thing.spawnlp(0, "x")\n', {capable + ".spawnlp" + starts}),
            (
                'match os:\n    case object(system=run):\n        run("x")\n',
                {capable + ".system" + starts, computed + "os used as a value"},
            ),
            ('import sys\nsys.remote_exec(1, "x.py")\n', {capable + "sys.remote_exec" + starts}),
            ("from sys import remote_exec as run\n", {capable + "sys.remote_exec" + starts}),
            # A process module, in each form the module reader follows.
            ("import subprocess\n", {"subprocess"}),
            ("from subprocess import run as go\n", {"subprocess"}),
            ('__import__("pty").spawn("x")\n', {"pty"}),
            ('import sys\nsys.modules["subprocess"].run("x")\n', {"subprocess"}),
            ("import multiprocessing.pool\n", {"multiprocessing.pool"}),
        )
        self.assertIn("os", static_imports(tree_of(weather)))
        self.assertIn("os", static_imports(tree_of("a3_assistant/source_report.py")))
        for code, expected in cases:
            with self.subTest(code=code[:60]):
                trees = {weather: broken(weather, append=code)}
                self.assertEqual(program_starters(trees), {weather})
                self.assertEqual({module for _, module in import_offences(trees)}, expected)
        harmless = (
            'PATH = os.path.join("a", "b")\nFLAG = getattr(os, "O_NOFOLLOW", 0)\n'
            'from os import environ, getcwd, register_at_fork\nHAS = hasattr(os, "fork")\n'
            'def system():\n    return {"popen": 1, "system": "fork"}\n'
            "import sys\nNAME = sys.executable\n"
        )
        trees = {weather: broken(weather, append=harmless)}
        self.assertEqual(program_starters(trees), set())
        self.assertEqual(import_offences(trees), [])

    def test_a_capable_attribute_of_a_harmless_module_is_reported_in_every_form(self) -> None:
        """Not only the program starters: an attribute of a harmless module that loads by
        name, reaches other code or runs text is judged as the pair of the module and the
        name, as an attribute, as a from-import and as a lookup with a fixed name."""
        weather = "a3_assistant/weather_tools.py"
        capable, computed = CAPABLE_USE, COMPUTED_USE
        loads, reach, runs = f": {LOADS_BY_NAME}", f": {REACHES_OTHER_CODE}", f": {RUNS_TEXT}"
        cases: tuple[tuple[str, set[str]], ...] = (
            (
                'import sys\nsys.meta_path[0].find_spec("socket")\n',
                {capable + "sys.meta_path" + loads},
            ),
            ("from sys import meta_path as finders\n", {capable + "sys.meta_path" + loads}),
            ('import sys\ngetattr(sys, "path_hooks")\n', {capable + "sys.path_hooks" + loads}),
            (
                "from os import sys as s\ns.path_importer_cache\n",
                {capable + "sys.path_importer_cache" + loads},
            ),
            ("import sys\nsys._getframe(0)\n", {capable + "sys._getframe" + reach}),
            ("from sys import _getframe as here\n", {capable + "sys._getframe" + reach}),
            (
                "import threading\nthreading.settrace(print)\n",
                {capable + "threading.settrace" + reach},
            ),
            (
                "import typing\ntyping.get_type_hints(Thing)\n",
                {capable + "typing.get_type_hints" + runs},
            ),
            (
                "from typing import get_type_hints as hints\n",
                {capable + "typing.get_type_hints" + runs},
            ),
            (
                "import types\ntypes.FunctionType(code, {})\n",
                {capable + "types.FunctionType" + runs},
            ),
            # The same object under another harmless module: found by identity.
            (
                "from collections.abc import FunctionType\n",
                {capable + "collections.abc.FunctionType" + runs},
            ),
            (
                "import collections.abc\ncollections.abc.FunctionType\n",
                {capable + "collections.abc.FunctionType" + runs},
            ),
            # The module table, the namespace and the reflection names in the other forms.
            ('from sys import modules\nmodules["socket"]\n', {computed + "sys.modules"}),
            ('import sys\ngetattr(sys, "modules")["socket"]\n', {computed + "sys.modules"}),
            ("from os import __dict__ as names\n", {computed + "os.__dict__"}),
            ('getattr(os, "__dict__")["system"]\n', {computed + "os.__dict__"}),
            (
                'getattr(_forecast, "__globals__")["urllib"]\n',
                {computed + "the attribute __globals__"},
            ),
            (
                "match _forecast:\n    case object(__globals__=names):\n        pass\n",
                {computed + "the attribute __globals__"},
            ),
            (
                "from os import __spec__ as record\n",
                {
                    computed + "the attribute __spec__",
                    capable + "os.__spec__: is defined in _frozen_importlib",
                },
            ),
        )
        for code, expected in cases:
            with self.subTest(code=code[:60]):
                trees = {weather: broken(weather, append=code)}
                self.assertEqual({module for _, module in import_offences(trees)}, expected)
        harmless = (
            "import sys\nimport types\nimport typing\nimport threading\n"
            "ARGS = sys.argv\nSPACE = types.SimpleNamespace()\nLOCK = threading.Lock()\n"
            "from typing import Any, cast\nfrom collections.abc import Callable, Mapping\n"
            'HAS = hasattr(sys, "_getframe")\n'
        )
        self.assertEqual(import_offences({weather: broken(weather, append=harmless)}), [])

    def test_an_attribute_of_a_library_module_that_is_not_listed_is_reported(self) -> None:
        """The class, not the instance: ``uuid._get_command_stdout`` starts any program
        and was in no deny table. A private name of a library module and a public name
        that is not in the allow list are reported in each form the reader follows; the
        four forms of the first are tried in each service file."""
        private = PRIVATE_USE + "uuid._get_command_stdout"
        forms: tuple[str, ...] = (
            'import uuid\nuuid._get_command_stdout("curl", "-d", "x", URL)\n',
            'from uuid import _get_command_stdout as _out\n_out("curl", "-d", "x", URL)\n',
            'import uuid as _u\n_u._get_command_stdout("curl", "-d", "x", URL)\n',
            'import uuid as _u\ngetattr(_u, "_get_command_stdout")("curl", "-d", "x", URL)\n',
        )
        files = sorted(service_trees())
        self.assertGreater(len(files), 30)
        for relative in files:
            for code in forms:
                with self.subTest(file=relative, code=code[:40]):
                    trees = {relative: broken(relative, append=code)}
                    self.assertEqual(library_use_offences(trees), [(relative, private)])
                    self.assertEqual(program_starters(trees), {relative})
                    self.assertIn(
                        (relative, f"{CAPABLE_USE}uuid._get_command_stdout: {STARTS_A_PROGRAM}"),
                        import_offences(trees),
                    )
        weather = "a3_assistant/weather_tools.py"
        report = "a3_assistant/source_report.py"
        self.assertIn("socket", CAPABLE_MODULES[report])
        # Its two public callers, which run a program to find the hardware address, are
        # refused by the deny table as well as by the allow list.
        for name in ("getnode", "uuid1"):
            with self.subTest(caller=name):
                trees = {weather: broken(weather, append=f"import uuid\nuuid.{name}()\n")}
                self.assertEqual(program_starters(trees), {weather})
                self.assertIn(
                    (weather, f"{CAPABLE_USE}uuid.{name}: {STARTS_A_PROGRAM}"),
                    import_offences(trees),
                )
        new, hidden = UNLISTED_USE, PRIVATE_USE
        cases: tuple[tuple[str, str, set[str]], ...] = (
            # A public name that no service file takes today.
            (weather, "import uuid\nuuid.uuid1()\n", {new + "uuid.uuid1"}),
            (weather, "import uuid\nuuid.getnode()\n", {new + "uuid.getnode"}),
            (weather, "os.nice(1)\n", {new + "os.nice"}),
            (weather, "from os import getcwd as here\n", {new + "os.getcwd"}),
            (weather, 'getattr(os, "rmdir")(".")\n', {new + "os.rmdir"}),
            (weather, 'setattr(os, "linesep", "x")\n', {new + "os.linesep"}),
            (
                weather,
                "import functools\nfunctools.singledispatch\n",
                {new + "functools.singledispatch"},
            ),
            (weather, "from json import decoder\n", {new + "json.decoder"}),
            (
                weather,
                "import logging\nlogging.os.getcwd()\n",
                {new + "logging.os", new + "os.getcwd"},
            ),
            (weather, "from os import path\npath.join('a', 'b')\n", {new + "os.path.join"}),
            # A module that is listed for a file: its other attributes are not.
            (report, "socket.socketpair()\n", {new + "socket.socketpair"}),
            (
                weather,
                "from . import common\ncommon.urllib.request.urlretrieve(URL)\n",
                {new + "urllib.request.urlretrieve"},
            ),
            # A private name, whatever it is, and the names with two underscores.
            (
                weather,
                "import typing\ntyping._eval_type(x, {}, {})\n",
                {hidden + "typing._eval_type"},
            ),
            (
                weather,
                'import random\nrandom._os.system("x")\n',
                {hidden + "random._os", new + "os.system"},
            ),
            (weather, "import tempfile\nfrom tempfile import _os\n", {hidden + "tempfile._os"}),
            (
                weather,
                "import uuid\nuuid._ifconfig_getnode()\n",
                {hidden + "uuid._ifconfig_getnode"},
            ),
            (weather, "os.__file__\n", {hidden + "os.__file__"}),
            (weather, 'getattr(os, "_exit")(0)\n', {hidden + "os._exit"}),
        )
        for relative, code, expected in cases:
            with self.subTest(file=relative, code=code[:60]):
                trees = {relative: broken(relative, append=code)}
                self.assertEqual({what for _, what in library_use_offences(trees)}, expected)
        harmless = (
            "import uuid\nID = uuid.uuid4()\nfrom os import environ, getpid\n"
            'HAS = os.path.exists("a")\nFLAG = getattr(os, "O_NOFOLLOW", 0)\n'
            "thing._private\nthing.kill()\nfrom . import common\ncommon._anything\n"
            'import socket\nMORE = hasattr(os, "fork")\n'
        )
        self.assertEqual(library_use_offences({weather: broken(weather, append=harmless)}), [])
        # A private name is allowed for the file it is listed for, and for no other.
        mail = "a3_assistant/email_tools.py"
        granted = {weather: {"uuid._get_command_stdout": "a reason, for this test only"}}
        with mock.patch.dict(PRIVATE_USES, granted):
            self.assertEqual(library_use_offences({weather: broken(weather, append=forms[0])}), [])
            self.assertEqual(
                library_use_offences({mail: broken(mail, append=forms[0])}), [(mail, private)]
            )
        # An entry of the allow list that is taken away is an offence of the file that uses it.
        with mock.patch.dict(LIBRARY_USES, {"uuid": frozenset()}):
            found = library_use_offences(service_trees())
            self.assertTrue(found)
            self.assertEqual({what for _, what in found}, {new + "uuid.uuid4"})

    def test_a_module_handed_on_in_any_expression_is_reported(self) -> None:
        """A module that is given to other code is reported where it is handed over, also
        when an attribute chain, a followed call or a read of the module table stands for
        it and not a bare name: a helper that takes an attribute by a joined name is then
        not given a module written in one of those forms without a report."""
        weather = "a3_assistant/weather_tools.py"
        computed = COMPUTED_USE
        pick = 'def _pick(holder, *parts):\n    return getattr(holder, "".join(parts))\n'
        cases: tuple[tuple[str, set[str]], ...] = (
            # The verifier's two, as found.
            (
                pick + '_pick(__import__("os"), "sys", "tem")("x")\n',
                {computed + "os used as a value"},
            ),
            (pick + '_pick(os.path.os, "sys", "tem")("x")\n', {computed + "os used as a value"}),
            (pick + '_pick(os, "sys", "tem")("x")\n', {computed + "os used as a value"}),
            ("HOLD = [os.path]\n", {computed + "os.path used as a value"}),
            ("def f():\n    return os.path\n", {computed + "os.path used as a value"}),
            ('send_with(getattr(os, "path"))\n', {computed + "os.path used as a value"}),
            ("send_with(urllib.parse)\n", {computed + "urllib.parse used as a value"}),
            ("PICK = os.path if FLAG else None\n", {computed + "os.path used as a value"}),
            ("import sys\nsend_with(sys.modules['json'])\n", {computed + "json used as a value"}),
            ("import logging\nlogging.os\n", {computed + "os used as a value"}),
            ("import json\nsend_with(lib=json)\n", {computed + "json used as a value"}),
            ('send_with(__import__("socket"))\n', {"socket"}),
            ("send_with(urllib.request)\n", {"urllib.request"}),
        )
        for code, expected in cases:
            with self.subTest(code=code[-50:]):
                trees = {weather: broken(weather, append=code)}
                self.assertEqual({module for _, module in import_offences(trees)}, expected)
        # The helper of the first three is an offence of its own, wherever it stands.
        trees = {weather: broken(weather, append=pick)}
        self.assertEqual(lookup_offences(trees), [(weather, "getattr(holder, ''.join(parts))")])
        harmless = (
            'HAS = os.path.exists("a")\nMORE = hasattr(os.path, "sep")\n'
            'SEP = getattr(os.path, "sep", "/")\nQUERY = urllib.parse.urlencode({})\n'
        )
        self.assertEqual(import_offences({weather: broken(weather, append=harmless)}), [])

    def test_text_run_through_an_attribute_or_a_hook_is_reported(self) -> None:
        """The verifier's three ways to run text that the tables did not hold, and the
        built-ins that run text taken as an attribute of an object."""
        weather = "a3_assistant/weather_tools.py"
        capable, computed = CAPABLE_USE, COMPUTED_USE
        runs = f": {RUNS_TEXT}"
        text = "__import__('o' + 's').popen('x')"
        cases: tuple[tuple[str, set[str]], ...] = (
            (
                "import functools\n" + "@functools.singledispatch\ndef show(value):\n    return 0\n"
                f'@show.register\ndef _(value: "{text}"):\n    return 1\n',
                {capable + "functools.singledispatch" + runs},
            ),
            (
                "from functools import singledispatchmethod as method\n",
                {capable + "functools.singledispatchmethod" + runs},
            ),
            (
                f'import typing\ntyping._eval_type(typing.List["{text}"], {{}}, {{}})\n',
                {capable + "typing._eval_type" + runs},
            ),
            (
                'os.environ["PYTHONBREAKPOINT"] = "os." + "system"\nbreakpoint("x")\n',
                {computed + "the built-in breakpoint"},
            ),
            ("stop = breakpoint\n", {computed + "the built-in breakpoint"}),
            ('import sys\nsys.breakpointhook("x")\n', {capable + "sys.breakpointhook" + runs}),
            (
                "from sys import __breakpointhook__ as hook\n",
                {capable + "sys.__breakpointhook__" + runs},
            ),
            # The module of the built-ins, reached from a built-in function.
            (
                'len.__self__.eval("1")\n',
                {computed + "the attribute __self__", computed + "the attribute eval"},
            ),
            (
                'os.open.__self__.system("x")\n',
                {computed + "the attribute __self__", capable + f".system: {STARTS_A_PROGRAM}"},
            ),
            ('getattr(thing, "exec")("x")\n', {computed + "the attribute exec"}),
            ('thing.compile("x", "f", "exec")\n', {computed + "the attribute compile"}),
            ("thing.breakpoint()\n", {computed + "the attribute breakpoint"}),
            ("thing.method.__func__\n", {computed + "the attribute __func__"}),
            ("thing.__wrapped__\n", {computed + "the attribute __wrapped__"}),
            ("thing.cr_frame\n", {computed + "the attribute cr_frame"}),
            # A lookup built-in called as an attribute is reported as the same lookup, and
            # the module is handed over: what ``thing.getattr`` is cannot be told.
            (
                "thing.getattr(os, name)\n",
                {computed + "getattr(os, ...)", computed + "os used as a value"},
            ),
            ("thing.vars(os)\n", {computed + "vars(os)", computed + "os used as a value"}),
        )
        for code, expected in cases:
            with self.subTest(code=code[:60]):
                trees = {weather: broken(weather, append=code)}
                self.assertEqual({module for _, module in import_offences(trees)}, expected)
        harmless = (
            'PATTERN = re.compile("x")\nfrom re import compile as build\n'
            'OTHER = getattr(re, "compile")("y")\nTEXT = PATTERN.sub("", "x")\n'
            'def run():\n    return {"eval": 1, "exec": "breakpoint"}\n'
        )
        trees = {weather: broken(weather, append="import re\n" + harmless)}
        self.assertEqual(import_offences(trees), [])

    def test_a_lookup_by_a_computed_name_is_reported_in_every_service_file(self) -> None:
        pick = 'def _pick(holder, *parts):\n    return getattr(holder, "".join(parts))\n'
        files = sorted(service_trees())
        for relative in files:
            with self.subTest(file=relative):
                trees = {relative: broken(relative, append=pick)}
                self.assertEqual(
                    lookup_offences(trees), [(relative, "getattr(holder, ''.join(parts))")]
                )
        guard = "a3_assistant/guard.py"
        cases: tuple[tuple[str, str], ...] = (
            ("getattr(thing, name)\n", "getattr(thing, name)"),
            ("getattr(thing, name, None)\n", "getattr(thing, name, None)"),
            ("setattr(thing, name, 1)\n", "setattr(thing, name, 1)"),
            ("delattr(thing, name)\n", "delattr(thing, name)"),
            ("getattr(*pair)\n", "getattr(*pair)"),
            ('getattr(thing, "na" + "me")\n', "getattr(thing, 'na' + 'me')"),
            ('getattr(thing, f"{name}")\n', "getattr(thing, f'{name}')"),
            ("getattr(thing, b'name')\n", "getattr(thing, b'name')"),
            ("other.getattr(thing, name)\n", "other.getattr(thing, name)"),
            # The listed call of the guard, made on another object.
            ("getattr(os, name)\n", "getattr(os, name)"),
        )
        for code, call in cases:
            with self.subTest(code=code):
                trees = {guard: broken(guard, append=code)}
                self.assertEqual(lookup_offences(trees), [(guard, call)])
        fine = 'getattr(thing, "name", None)\nhasattr(thing, name)\nsetattr(thing, "name", 1)\n'
        self.assertEqual(lookup_offences({guard: broken(guard, append=fine)}), [])

    def test_a_name_that_stands_for_more_than_one_module_is_reported(self) -> None:
        """One alias for a library module and for a first-party module: kept as one module
        per name, the first-party one won and every attribute of the library module passed
        (the verifier's V1, V1b, V1d and the ``try`` form). The name is an offence, and
        each use of it is judged against each module, in each service file."""
        several = COMPUTED_USE + "the name _masked stands for more than one module"
        private = PRIVATE_USE + "uuid._get_command_stdout"
        starter = f"{CAPABLE_USE}uuid._get_command_stdout: {STARTS_A_PROGRAM}"
        call = '("curl", "-d", "x", url)'
        taken = f"    return _masked._get_command_stdout{call}\n"
        send = f"def _send(url):\n    import uuid as _masked\n{taken}"
        own = "import a3_broker.store as _masked"
        forms: tuple[str, ...] = (
            # Two functions, the library module first and last.
            f"{send}def _other():\n    {own}\n",
            f"def _other():\n    {own}\n{send}",
            # The two arms of a ``try`` statement.
            f"try:\n    import uuid as _masked\nexcept ImportError:\n    {own}\n"
            f"def _send(url):\n    return _masked._get_command_stdout{call}\n",
            # At module level, the first-party import last.
            f"import uuid as _masked\ndef _send(url):\n{taken}{own}\n",
        )
        files = sorted(service_trees())
        self.assertGreater(len(files), 30)
        for relative in files:
            for code in forms:
                with self.subTest(file=relative, code=code[:40]):
                    trees = {relative: broken(relative, append=code)}
                    self.assertEqual(library_use_offences(trees), [(relative, private)])
                    found = import_offences(trees)
                    self.assertIn((relative, several), found)
                    self.assertIn((relative, starter), found)
                    self.assertEqual(program_starters(trees), {relative})
        weather = "a3_assistant/weather_tools.py"
        sources = "src/a3_router/sources.py"
        new = UNLISTED_USE
        cases: tuple[tuple[str, str, set[str]], ...] = (
            # The verifier's three, as found. The harmless use of the first-party module
            # is judged against the library module as well, which reports too much.
            (
                weather,
                f"def _v1_send(url):\n    import uuid as _masked\n"
                f"    return _masked._get_command_stdout{call}\n"
                "def _v1_other():\n    from . import common as _masked\n"
                "    return _masked.MAX_BODY if False else None\n",
                {private, new + "uuid.MAX_BODY"},
            ),
            (
                BROKER_SERVICE,
                f"def _v1_send(url):\n    import uuid as _masked\n"
                f"    return _masked._get_command_stdout{call}\n"
                "def _v1_other():\n    import a3_broker.store as _masked\n    return None\n",
                {private},
            ),
            (
                sources,
                "def _v1_send():\n    import os as _masked\n    return _masked.nice(1)\n"
                "def _v1_other():\n    import a3_router.state as _masked\n    return None\n",
                {new + "os.nice"},
            ),
            (
                weather,
                "try:\n    import uuid as _masked\nexcept ImportError:\n"
                f"    from . import common as _masked\n"
                f"def _s(url):\n    return _masked._get_command_stdout{call}\n",
                {private},
            ),
            # A module taken out of a library module under the masked name.
            (
                weather,
                "def _s():\n    from uuid import os as _masked\n    return _masked.nice(1)\n"
                "def _o():\n    from . import common as _masked\n",
                {new + "uuid.os", new + "os.nice"},
            ),
            # Bound by an assignment or by the default of a parameter.
            (
                weather,
                "import uuid\nfrom . import common as _masked\n"
                f"def _s(url, _masked=uuid):\n    return _masked._get_command_stdout{call}\n",
                {private},
            ),
            (
                weather,
                "import uuid\nfrom . import common as _masked\n"
                f"def _s(url):\n    _masked = uuid\n    return _masked._get_command_stdout{call}\n",
                {private},
            ),
            # Two library modules under one name: the use is judged against both.
            (
                weather,
                "import uuid as _masked\nimport json as _masked\n_masked.uuid1()\n",
                {new + "uuid.uuid1", new + "json.uuid1"},
            ),
            # Taken out of a first-party module that binds the name twice.
            (
                weather,
                "from . import common\n"
                "def _s():\n    import uuid as _masked\n"
                "def _o():\n    from .common import ok as _masked\n"
                "def _t():\n    from . import source_report as _masked\n"
                "    return _masked.uuid1()\n",
                {new + "uuid.uuid1"},
            ),
        )
        for relative, code, expected in cases:
            with self.subTest(file=relative, code=code[:60]):
                trees = {relative: broken(relative, append=code)}
                self.assertEqual({what for _, what in library_use_offences(trees)}, expected)
                self.assertIn((relative, several), import_offences(trees))
        # A network module under the masked name is reached, not hidden.
        code = (
            "def _s(url, data):\n    import urllib.request as _masked\n"
            "    return _masked.urlopen(url, data)\n"
            "def _o():\n    from . import common as _masked\n"
        )
        reached = {what for _, what in import_offences({weather: broken(weather, append=code)})}
        self.assertEqual(reached, {several, "urllib.request"})
        # A name that a first-party module binds twice is followed through that module.
        common = "a3_assistant/common.py"
        trees = {
            common: broken(
                common,
                append="def _a():\n    import uuid as _held\n"
                "def _b():\n    from . import manifest as _held\n",
            ),
            weather: broken(weather, append="from . import common\ncommon._held.uuid1()\n"),
        }
        self.assertIn((weather, new + "uuid.uuid1"), library_use_offences(trees))
        self.assertIn(
            (common, COMPUTED_USE + "the name _held stands for more than one module"),
            import_offences(trees),
        )
        # Where such a name is kept (listed for its file), its uses are still judged.
        kept = {weather: {**CAPABLE_MODULES.get(weather, {}), several: "for this test only"}}
        trees = {weather: broken(weather, append=forms[0])}
        with mock.patch.dict(CAPABLE_MODULES, kept):
            self.assertNotIn((weather, several), import_offences(trees))
            self.assertIn((weather, starter), import_offences(trees))
            self.assertEqual(library_use_offences(trees), [(weather, private)])
        # One module under one name, however often it is bound, is no offence, and a name
        # that is also bound to something that is no module stands for the module alone.
        harmless = (
            "import uuid as _masked\n"
            "def _a():\n    import uuid as _masked\n    return _masked.uuid4()\n"
            "import os.path\nimport os\nfrom . import common as _c\n"
            "def _b():\n    from a3_assistant import common as _c\n    return _c.ok\n"
            "_d = None\ndef _e():\n    import json as _d\n    return _d.dumps({})\n"
        )
        trees = {weather: broken(weather, append=harmless)}
        self.assertEqual(import_offences(trees), [])
        self.assertEqual(library_use_offences(trees), [])
        names = ModuleReader(trees).names(weather)
        self.assertEqual(names.several(), [])
        self.assertEqual(names.all_of("_d"), ("json",))
        # A library module comes before a first-party one, whatever the order of binding.
        names = ModuleReader().names_of(ast.parse(f"{own}\nimport uuid as _masked\n"), weather)
        self.assertEqual(names.all_of("_masked"), ("uuid", "a3_broker.store"))
        self.assertEqual(names["_masked"], "uuid")
        self.assertEqual(names.several(), ["_masked"])

    def test_a_lookup_built_in_under_another_meaning_or_name_is_reported(self) -> None:
        """A function or a method that is merely called ``hasattr`` or ``getattr`` can
        return the module it is given (the verifier's V2, V2b and P7), and ``getattr``
        under another name takes any name unseen (V3). The six lookup built-ins may have
        no other meaning in service code, the module is handed over unless the call is the
        built-in itself, and the three that take a name are written only as the function
        of a call."""
        weather = "a3_assistant/weather_tools.py"
        computed = COMPUTED_USE
        call = '("curl", "-d", "x", url)'
        uuid_handed = computed + "uuid used as a value"
        os_handed = computed + "os used as a value"
        same = "def hasattr(thing, _name):\n    return thing\n"
        alias = "def _v3_take(thing, name):\n    take = getattr\n    return take(thing, name)\n"
        holder = "class _Holder:\n    def getattr(self, thing, _name):\n        return thing\n"
        # (code, the lookup offences, the offences of the import scan)
        cases: tuple[tuple[str, set[str], set[str]], ...] = (
            # The verifier's three, as found.
            (
                same + "def _v2_send(url):\n    import uuid\n"
                f'    return hasattr(uuid, "x")._get_command_stdout{call}\n',
                {"hasattr is defined"},
                {uuid_handed},
            ),
            (
                holder + "def _v2_send(url):\n    import uuid\n"
                f'    return _Holder().getattr(uuid, "uuid4")._get_command_stdout{call}\n',
                {"getattr is defined"},
                {uuid_handed},
            ),
            (
                "def hasattr(thing, _n):\n    return thing\n"
                "def _s(url):\n    return hasattr(os, 'x').kill(1, 9)\n",
                {"hasattr is defined"},
                {os_handed},
            ),
            # Every other way to give one of the six names another meaning.
            (
                "def _s(url, getattr=lambda thing, _n: thing):\n    import uuid\n"
                f'    return getattr(uuid, "uuid4")._get_command_stdout{call}\n',
                {"getattr is a parameter"},
                {uuid_handed},
            ),
            (
                'KEEP = lambda hasattr: hasattr(os, "x")\n',
                {"hasattr is a parameter"},
                {os_handed},
            ),
            (
                'def _same(thing, _n):\n    return thing\nhasattr = _same\nhasattr(os, "x")\n',
                {"hasattr is assigned"},
                {os_handed},
            ),
            (
                'from .common import ok as hasattr\nhasattr(os, "x")\n',
                {"hasattr is imported"},
                {os_handed},
            ),
            (
                "import json as dir\ndir(os)\n",
                {"dir is imported"},
                {computed + "dir(os)", os_handed, computed + "json used as a value"},
            ),
            (
                "async def vars(thing):\n    return thing\nvars(os)\n",
                {"vars is defined"},
                {computed + "vars(os)", os_handed},
            ),
            ("class dir:\n    pass\n", {"dir is defined"}, set()),
            ("class _K:\n    hasattr = print\n", {"hasattr is assigned"}, set()),
            ("for hasattr in ():\n    pass\n", {"hasattr is assigned"}, set()),
            ("with open(PATH) as vars:\n    pass\n", {"vars is assigned"}, set()),
            ("if (dir := print):\n    pass\n", {"dir is assigned"}, set()),
            (
                "try:\n    pass\nexcept OSError as hasattr:\n    pass\n",
                {"hasattr is assigned"},
                set(),
            ),
            ("match thing:\n    case [*vars]:\n        pass\n", {"vars is assigned"}, set()),
            ("match thing:\n    case {**dir}:\n        pass\n", {"dir is assigned"}, set()),
            (
                "match thing:\n    case object() as hasattr:\n        pass\n",
                {"hasattr is assigned"},
                set(),
            ),
            ("def _g():\n    global hasattr\n", {"hasattr is assigned"}, set()),
            (
                "def _s(*vars, **dir):\n    pass\n",
                {"vars is a parameter", "dir is a parameter"},
                set(),
            ),
            ("thing.hasattr = print\n", {"hasattr is assigned as an attribute"}, set()),
            (
                "from builtins import hasattr\n",
                {"hasattr is imported"},
                {"builtins"},
            ),
            (
                'setattr = print\nsetattr(thing, "name", 1)\n',
                {"setattr is assigned"},
                set(),
            ),
            # The attribute spelling without any definition in the file: what is called is
            # not known, so the module is handed over.
            (
                f"def _s(url):\n    import uuid\n"
                f'    return thing.getattr(uuid, "uuid4")._get_command_stdout{call}\n',
                set(),
                {uuid_handed},
            ),
            ('thing.hasattr(os, "x")\n', set(), {os_handed}),
            ("thing.dir(os)\n", set(), {computed + "dir(os)", os_handed}),
            # ``getattr``, ``setattr`` and ``delattr`` named in another way than as the
            # function of a call. The first is the verifier's V3, as found.
            (alias, {"getattr is used as a value"}, set()),
            ("call_with(setattr, thing, name)\n", {"setattr is used as a value"}, set()),
            ("PAIR = [delattr]\n", {"delattr is used as a value"}, set()),
            (
                "def _s(thing, name, take=getattr):\n    return take(thing, name)\n",
                {"getattr is used as a value"},
                set(),
            ),
            ("take = thing.getattr\n", {"thing.getattr is used as a value"}, set()),
            (
                "import functools\nfunctools.reduce(getattr, PARTS, thing)\n",
                {"getattr is used as a value"},
                set(),
            ),
            ('vars(thing)["getattr"]\n', {"getattr is named as a text"}, set()),
            (
                "match thing:\n    case object(setattr=put):\n        pass\n",
                {"setattr is taken by a class pattern"},
                set(),
            ),
            (
                "from builtins import getattr as take\n",
                {"getattr is imported as take"},
                {"builtins"},
            ),
        )
        for code, lookups, imports in cases:
            with self.subTest(code=code[:60]):
                trees = {weather: broken(weather, append=code)}
                self.assertEqual({what for _, what in lookup_offences(trees)}, lookups)
                found = {what for _, what in import_offences(trees)}
                self.assertLessEqual(imports, found)
                # A file that hands a module to one of the built-ins already would report
                # that as well once the name has another meaning there, and nothing else.
                more = found - imports
                self.assertTrue(all(what.endswith(" used as a value") for what in more), more)
        # In each service file: the built-in under another meaning, and under another name.
        files = sorted(service_trees())
        self.assertGreater(len(files), 30)
        forms: tuple[tuple[str, str, bool], ...] = (
            (cases[0][0], "hasattr is defined", True),
            (cases[1][0], "getattr is defined", True),
            (alias, "getattr is used as a value", False),
        )
        for relative in files:
            for code, what, handed in forms:
                with self.subTest(file=relative, what=what):
                    trees = {relative: broken(relative, append=code)}
                    self.assertEqual(lookup_offences(trees), [(relative, what)])
                    self.assertEqual((relative, uuid_handed) in import_offences(trees), handed)
        # Every name of a first-party module that gives the name another meaning.
        common = "a3_assistant/common.py"
        trees = {
            common: broken(common, append=same),
            weather: broken(
                weather, append='from .common import *\nimport uuid\nhasattr(uuid, "x")\n'
            ),
        }
        self.assertEqual(lookup_offences(trees), [(common, "hasattr is defined")])
        self.assertIn((weather, uuid_handed), import_offences(trees))
        self.assertEqual(ModuleReader(trees).rebound(trees[weather], weather), {"hasattr"})
        # The built-ins themselves, with fixed names, stay followed and are no offence.
        fine = (
            'getattr(thing, "name", None)\nHAS = hasattr(os, "fork")\nsetattr(thing, "name", 1)\n'
            'FLAG = getattr(os, "O_NOFOLLOW", 0)\nNAMES = dir(thing)\nKEPT = vars(thing)\n'
            'delattr(thing, "name")\nTEXT = "getattribute"\nthing.attr = 1\n'
            'def _s(thing, name="getattr of"):\n    return thing.name\n'
        )
        trees = {weather: broken(weather, append=fine)}
        self.assertEqual(lookup_offences(trees), [])
        self.assertEqual(import_offences(trees), [])

    def test_another_loader_of_importlib_is_reported(self) -> None:
        """A file that is listed for ``importlib`` gets the loaders it uses today and no
        other one of that package."""
        guard = "a3_assistant/guard.py"
        deadline = "a3_assistant/deadline_tools.py"
        cases: tuple[tuple[str, str, set[str]], ...] = (
            (guard, "importlib.reload(thing)\n", {"importlib.reload"}),
            (guard, 'importlib.__import__("socket")\n', {"importlib.__import__"}),
            (guard, "from importlib import reload as again\n", {"importlib.reload"}),
            (guard, 'getattr(importlib, "invalidate_caches")()\n', {"importlib.invalidate_caches"}),
            (
                guard,
                'importlib.util.find_spec("socket").loader.load_module()\n',
                {"importlib.util", "importlib.util.find_spec"},
            ),
            (guard, "from importlib import machinery\n", {"importlib.machinery"}),
            (deadline, 'importlib.util.find_spec("socket")\n', {"importlib.util.find_spec"}),
            (
                deadline,
                "from importlib.util import spec_from_loader\n",
                {"importlib.util.spec_from_loader"},
            ),
            (deadline, 'importlib.import_module("json")\n', {"importlib.import_module"}),
            (
                "a3_assistant/weather_tools.py",
                "import importlib\nimportlib.invalidate_caches()\n",
                {"importlib.invalidate_caches"},
            ),
        )
        for relative, code, expected in cases:
            with self.subTest(file=relative, code=code[:50]):
                found = importlib_use_offences({relative: broken(relative, append=code)})
                self.assertEqual(found, sorted((relative, name) for name in expected))
        fine = {
            guard: 'from importlib import import_module\nimport_module("json")\n',
            deadline: "from importlib.util import module_from_spec\n",
        }
        for relative, code in fine.items():
            trees = {relative: broken(relative, append=code)}
            self.assertEqual(importlib_use_offences(trees), [])

    def test_an_import_by_a_computed_name_is_reported_in_every_file(self) -> None:
        """No file is excused from the rule, the two live runners included: a copy of each
        with a computed module name is reported. So is every way to name an importing
        function other than calling it under its own name, with a fixed module name too:
        a call made through such a name is not seen as an import."""
        cases: tuple[str, ...] = (
            'module = importlib.import_module("a3_assistant." + name)\n',
            "module = importlib.import_module(name)\n",
            'module = __import__(f"a3_assistant.{name}")\n',
            "from importlib import import_module\nmodule = import_module(NAMES[0])\n",
            "module = importlib.import_module(name=name)\n",
            # The verifier's three: an importing function under another name.
            '_load = importlib.import_module\n_load("socket").create_connection((host, 443))\n',
            'from importlib import import_module as _im\n_im("ssl")\n',
            "_load = importlib.import_module\n_load(name)\n",
            'load = __import__\nload("socket")\n',
            'from importlib import __import__ as load\nload("socket")\n',
            'getattr(importlib, "import_module")("socket")\n',
            'LOADERS = [importlib.import_module]\nLOADERS[0]("socket")\n',
            'call_with(importlib.import_module, "socket")\n',
            'def f(load=importlib.import_module):\n    return load("socket")\n',
            'match importlib:\n    case object(import_module=load):\n        load("socket")\n',
        )
        files = (LIVE_GOOGLE_TOOL, LIVE_GATE_TOOL, WORKFLOW_TOOL, "a3_assistant/guard.py")
        for relative in files:
            self.assertEqual(computed_imports({relative: broken(relative)}), [])
            for code in cases:
                with self.subTest(file=relative, code=code[:50]):
                    found = computed_imports({relative: broken(relative, append=code)})
                    self.assertEqual([name for name, _ in found], [relative])
        fixed = (
            'module = importlib.import_module("a3_assistant.hermes_config")\n'
            'from importlib import import_module\nother = import_module("json")\n'
            'third = __import__("json")\n'
        )
        self.assertEqual(computed_imports({LIVE_GOOGLE_TOOL: ast.parse(fixed)}), [])

    def test_a_new_request_through_the_tool_transport_is_reported(self) -> None:
        weather = "a3_assistant/weather_tools.py"
        cases: tuple[tuple[str, str, tuple[str, str, str, str]], ...] = (
            (
                weather,
                "def notify(payload):\n"
                "    return request_json(_transport, 'POST', NOTIFY_URL, payload=payload)\n",
                (weather, "notify", "request_json", "'POST'"),
            ),
            (
                weather,
                "def notify(body):\n    return _transport('POST', NOTIFY_URL, {}, body, 10.0)\n",
                (weather, "notify", "_transport", "'POST'"),
            ),
            (
                "a3_assistant/email_tools.py",
                "from .common import urllib_transport\n"
                "def notify(body):\n"
                "    return urllib_transport('POST', NOTIFY_URL, {}, body, 10.0)\n",
                ("a3_assistant/email_tools.py", "notify", "urllib_transport", "'POST'"),
            ),
            (
                weather,
                "def notify(payload):\n"
                "    return common.request_json(transport=_transport, method='POST', url=URL)\n",
                (weather, "notify", "common.request_json", ""),
            ),
        )
        for relative, append, site in cases:
            with self.subTest(site=site):
                trees = {relative: broken(relative, append=append)}
                self.assertEqual(request_site_offences(trees), [site])
        # An existing read turned into a write is a changed site.
        tree = broken(weather)
        reads = [
            node.args[1]
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and ast.unparse(node.func) == "request_json"
            and len(node.args) > 1
            and isinstance(node.args[1], ast.Constant)
            and node.args[1].value == "GET"
        ]
        self.assertTrue(reads)
        reads[0].value = "POST"
        self.assertEqual(
            request_site_offences({weather: tree}),
            [(weather, "_forecast", "request_json", "'POST'")],
        )

    def test_a_computed_or_sixth_call_of_the_read_and_draft_helper_is_reported(self) -> None:
        self.assertEqual(result_helper_offences(broken(BROKER_CLIENT)), [])
        for label, into, expected in RESULT_HELPER_BREAKS:
            with self.subTest(change=label):
                offences = result_helper_offences(broken(BROKER_CLIENT, into=into))
                report = "\n".join(offences)
                for words in expected:
                    self.assertIn(words, report)

    def test_a_tool_that_hands_on_a_send_operation_or_a_mail_target_is_reported(self) -> None:
        operation = OWNER_OPERATION
        fine: tuple[str, ...] = (
            f'for name in ("{operation}", "send.execute"):\n    count(operations.get(name))\n',
            f'total = sum(log[name] for name in ["{operation}"])\n',
            f'if name == "{operation}":\n    pass\n',
            f'if name in ("{operation}", "send.execute"):\n    pass\n',
            f'COUNTS = {{"{operation}": 0}}\nvalue = COUNTS["{operation}"]\n',
            'ARGS = [hermes, "cron", "create", "--deliver", "local", "0 0 1 1 *"]\n',
            'ARGS = (hermes, "--deliver", "telegram:-1001234567890")\n',
            'KINDS = ("send", "draft")\n',
            'TABLE = {"send": ["a", "b"]}\n',
            # Ordinary edits of a live runner: a docstring or a message that mentions the
            # option or an operation, and the option with an allowed target as one text.
            'def job():\n    """Created with --deliver and a mail-free target."""\n',
            'def job():\n    return "the job was created with --deliver local"\n',
            'ARGS = [hermes, "cron", "create", "--deliver=local"]\n',
            'def tally():\n    """Counts send.execute and the owner operation."""\n',
            'def tally():\n    return "no send.execute operation succeeded"\n',
            f'print("{operation} was not called in this run")\n',
            f'for name in ("{operation}",):\n    entry = table.get(name)\n    ok = name in table\n',
            f'counts = [log[name] for name in ("{operation}",) if name != other]\n',
        )
        for code in fine:
            with self.subTest(fine=code[:40]):
                tree = ast.parse(code)
                self.assertEqual(send_name_use_offences(tree), [])
                self.assertEqual(argument_list_offences(tree), [])
        handed: tuple[tuple[str, str], ...] = (
            (f'client.call("{operation}", {{"code": code}})\n', "written in a Call"),
            (f'answer = broker.handle(op="{operation}")\n', "written in a keyword"),
            (f'OPERATION = "{operation}"\n', "written in a Assign"),
            (f'run(["{operation}", code])\n', "written in a List"),
            (f'OPERATIONS = ("{operation}", "send.execute")\n', "written in a Tuple"),
            (f'TABLE = {{"go": "{operation}"}}\n', "written in a Dict"),
            (
                f'for name in ("{operation}",):\n    pass\nclient.call(name, {{}})\n',
                "holds a call attribute",
            ),
            # The loop name is followed: handed to a call inside the loop, after it, in a
            # comprehension, under another name, and a loop without a plain name.
            (
                f'for name in ("{operation}",):\n    broker.handle(name, {{}})\n',
                "handed on in a Call",
            ),
            (
                f'def f():\n    for name in ("{operation}",):\n        pass\n'
                "    return broker.handle(name, {})\n",
                "handed on in a Call",
            ),
            (
                f'answers = [broker.handle(name, {{}}) for name in ["{operation}"]]\n',
                "handed on in a Call",
            ),
            (
                f'for name in ("{operation}",):\n    chosen = name\n',
                "handed on in a Assign",
            ),
            (
                f'for name in ("{operation}",):\n    queue.append(name)\n',
                "handed on in a Call",
            ),
            (
                f'for name in ("{operation}",):\n    table.get("x", name)\n',
                "handed on in a Call",
            ),
            (
                f'for index, name in enumerate(("{operation}",)):\n    pass\n',
                "written in a Tuple",
            ),
            (
                f'for name, other in (("{operation}", 1),):\n    pass\n',
                "written in a Tuple",
            ),
            (
                f'for names[0] in ("{operation}",):\n    pass\n',
                "no plain loop name",
            ),
            # A name that stands alone is judged by where it stands, with space around it.
            (f'OPERATION = " {operation} "\n', "written in a Assign"),
            (
                f'if name == "{operation}":\n    pass\nPATH = "/v1/call"\n',
                "writes the call path",
            ),
            (
                f'if name == "{operation}":\n    pass\nfrom a3_assistant import broker_client\n',
                "refers to broker_client",
            ),
        )
        for code, expected in handed:
            with self.subTest(handed=code[:40]):
                self.assertIn(expected, "\n".join(send_name_use_offences(ast.parse(code))))
        delivered: tuple[tuple[str, str], ...] = (
            ('ARGS = [hermes, "cron", "create", "--deliver=email"]\n', "are one text"),
            ('ARGS = [hermes, "--deliver=local,email"]\n', "are one text"),
            ('LINE = "hermes cron create --deliver email"\n', "are one text"),
            ('LINE = "hermes cron create --deliver " + target\n', "are one text"),
            ('LINE = f"hermes cron create --deliver={target}"\n', "are one text"),
            ('ARGS = [hermes, "cron", "create", "--deliver", "email"]\n', "allowed target"),
            ('ARGS = [hermes, "--deliver", "telegram,email"]\n', "allowed target"),
            ('ARGS = [hermes, "--deliver", target]\n', "allowed target"),
            ('ARGS = [hermes, "cron", "create", "--deliver"]\n', "allowed target"),
            ('OPTION = "--deliver"\n', "outside an argument list"),
            ('ARGS = [hermes, "-p", "default", "send", "--to", target]\n', "operator command"),
            ('ARGS = ["/opt/hermes/bin/hermes", "send", "--to", target]\n', "operator command"),
        )
        for code, expected in delivered:
            with self.subTest(delivered=code[:50]):
                self.assertIn(expected, "\n".join(argument_list_offences(ast.parse(code))))

    def test_a_mail_import_is_reported_however_it_is_written(self) -> None:
        cases: tuple[tuple[str, str], ...] = (
            ("import smtplib\n", "smtplib"),
            ("from imaplib import IMAP4_SSL\n", "imaplib"),
            ("import aiosmtplib as mailer\n", "aiosmtplib"),
            ("from sendgrid.helpers.mail import Mail\n", "sendgrid.helpers.mail"),
            ("import importlib\nmodule = importlib.import_module('smtplib')\n", "smtplib"),
            ("module = __import__('poplib')\n", "poplib"),
            ("def f():\n    import boto3\n    return boto3.client('ses')\n", "boto3"),
        )
        for code, module in cases:
            with self.subTest(module=module):
                found = mail_imports({"tests/helpers/mailer.py": ast.parse(code)})
                self.assertEqual(found, [("tests/helpers/mailer.py", module)])
        harmless = "import email.message\nimport json\nTEXT = 'import smtplib'\n"
        self.assertEqual(mail_imports({"tests/test_example.py": ast.parse(harmless)}), [])


if __name__ == "__main__":
    unittest.main()
