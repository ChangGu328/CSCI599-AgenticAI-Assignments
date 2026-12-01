"""Run the *same* planning structure test on the release graph or one inert mutation.

For T-PLAN-05 and T-PLAN-09: the release check must exit zero; each control
must exit one with an assertion about its missing or extra edge. Only graph
metadata is inspected. Nothing invokes the graph, opens a database or starts
an application. No mutation can be selected through the service configuration.
"""

from __future__ import annotations

import argparse
import unittest
from unittest import mock

from test_app_m4_planning import GraphStructureTest, _mutant

from desk.planning.structure import edges_of, paths_to


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("variant", choices=("release", "no-check-replan", "no-verify-replan", "extra-decide-edge"))
    variant = parser.parse_args().variant
    test = GraphStructureTest("test_the_release_wiring_passes_the_structural_check")
    if variant == "release":
        compiled = test.release()
    elif variant == "extra-decide-edge":
        compiled = _mutant(test.services(), add=("dispatch", "decide"))
    else:
        source = "check" if variant == "no-check-replan" else "verify"
        compiled = _mutant(test.services(), drop=(source, "replan"))
    paths = paths_to(edges_of(compiled), "decide")
    print(f"{variant}: {sum('verify' in path for path in paths)}/{len(paths)} paths to decide pass verify", flush=True)
    with mock.patch.object(test, "release", return_value=compiled):
        result = unittest.TextTestRunner(verbosity=2).run(test)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
