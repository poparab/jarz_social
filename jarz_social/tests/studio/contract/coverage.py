"""Which contract endpoints are built.

    python -m jarz_social.tests.studio.contract.coverage

Reads the endpoint names from the vendored contract (``check_fixtures.ENDPOINTS``) and the ``@studio_endpoint``
functions actually present under ``jarz_social/api/studio/``, and prints: built, missing (by group) and built but
not in the contract. ``missing()`` / ``built()`` / ``extra()`` return the same as sets for a test.
"""

from __future__ import annotations

import importlib
import pkgutil
import sys
from collections import defaultdict

from jarz_social.tests import _frappe_stub  # noqa: F401  (a bench is not needed to import the API modules)
from jarz_social.tests.studio.contract import ENDPOINTS

API_PACKAGE = "jarz_social.api.studio"
# Endpoint groups that are not in the frozen contract yet (they await a contract bump); built() leaves them out.
EXTENSION_GROUPS = {"assistant", "share"}


def built() -> set[str]:
	"""``{"group.function"}`` of every ``@studio_endpoint`` function under ``api/studio``."""
	package = importlib.import_module(API_PACKAGE)
	found = set()
	for info in pkgutil.iter_modules(package.__path__):
		if info.name.startswith("_") or info.name in EXTENSION_GROUPS:
			continue
		module = importlib.import_module(f"{API_PACKAGE}.{info.name}")
		for name, fn in vars(module).items():
			if name.startswith("_") or not callable(fn):
				continue
			if hasattr(fn, "__wrapped__") and getattr(fn, "__module__", None) == module.__name__:
				found.add(f"{info.name}.{name}")
	return found


def missing() -> set[str]:
	return set(ENDPOINTS) - built()


def extra() -> set[str]:
	return built() - set(ENDPOINTS)


def _by_group(names) -> dict[str, list[str]]:
	groups = defaultdict(list)
	for n in sorted(names):
		group, _, fn = n.partition(".")
		groups[group].append(fn)
	return dict(sorted(groups.items()))


def report() -> str:
	have, want = built(), set(ENDPOINTS)
	lines = [f"contract endpoints: {len(want)}   built: {len(have & want)}   missing: {len(want - have)}"]
	lines.append("\nBUILT")
	for group, fns in _by_group(have & want).items():
		lines.append(f"  {group} ({len(fns)}): {', '.join(fns)}")
	lines.append("\nMISSING")
	for group, fns in _by_group(want - have).items():
		lines.append(f"  {group} ({len(fns)}): {', '.join(fns)}")
	lines.append("\nBUILT BUT NOT IN THE CONTRACT")
	lines.extend(f"  {n}" for n in sorted(have - want)) if have - want else lines.append("  none")
	return "\n".join(lines)


if __name__ == "__main__":
	print(report())
	sys.exit(0)
