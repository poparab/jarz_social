"""Studio tests. Importing the package installs the fake frappe (a no-op inside a bench), so test modules may
import the code under test in any order."""

from jarz_social.tests import _frappe_stub  # noqa: F401
