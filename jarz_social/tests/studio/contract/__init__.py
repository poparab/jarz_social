"""The API contract, vendored for the tests (see check_fixtures.py for the version stamp and the source).

    from jarz_social.tests.studio.contract import assert_matches_shape

    assert_matches_shape(result, "settings.rules")        # an endpoint name, or
    assert_matches_shape(item, "Flavour")                 # a shape name, or any type expression: "[Rule]", "Page<Claim>"

Checks required keys, no unknown keys, types, enums, nullability and the date / datetime / time formats, with
the same checker the contract repo runs on its fixtures.
"""

from __future__ import annotations

import json
from pathlib import Path

from jarz_social.tests.studio.contract import check_fixtures as _cf

CONTRACT_VERSION = _cf.CONTRACT_VERSION
ENUMS = _cf.ENUMS
SHAPES = _cf.SHAPES
ENDPOINTS = _cf.ENDPOINTS
VARIANT_TYPES = _cf.VARIANT_TYPES
FIXTURES = Path(__file__).resolve().parent / "fixtures"


def assert_matches_shape(result, name: str) -> None:
	"""Raise ``AssertionError`` listing every way ``result`` differs from the contract type ``name``."""
	typ = ENDPOINTS.get(name, name)
	errs: list[str] = []
	_cf.type_ok(result, typ, name, errs)
	if errs:
		raise AssertionError(f"{name} does not match the contract ({typ}):\n  " + "\n  ".join(errs[:12]))


def assert_error_envelope(body, code: str) -> None:
	"""``body`` is what the client reads on a failure: ``{"error": {...}}`` with the given ``code``."""
	assert_matches_shape(body, "ErrorEnvelope")
	if body["error"]["code"] != code:
		raise AssertionError(f"expected error code {code}, got {body['error']['code']}")


def load_fixture(name: str):
	"""A vendored fixture by file stem, e.g. ``load_fixture("settings.rules")``."""
	return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
