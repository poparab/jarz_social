# Writing a Studio endpoint

Contract: `systems/studio-rebuild/API_CONTRACT.md` v1.0 (marketing repo, frozen). Vendored shapes and fixtures:
`jarz_social/tests/studio/contract/`. Never edit those; ask for a contract bump.

One file per group here (`today.py`, `pieces.py`, ...). An API function is thin: decorator, parse, one service call.

```python
from jarz_social.api.studio import roles                      # F, L, C, S, V, U and the common sets
from jarz_social.api.studio._endpoint import UNSET, Json, provided, studio_endpoint

@studio_endpoint(roles=roles.FOUNDER_ONLY, write=True, idempotent=True)
def rule_set(rule_key: str | None = None, value: float | None = None, request_id: str = ""):
    return settings_api.rule_set(rule_key, value)              # logic lives in services/studio/
```

## The decorator
- `roles=`: Frappe role names; System Manager always passes; empty = any signed-in user. Guest -> UNAUTHENTICATED.
- `write=True`: refuses in Shadow mode (`SHADOW_MODE`, 423). Every POST that changes anything sets it.
- `idempotent=True`: the function must declare `request_id`. The first result is kept 24 h per (user, function,
  request_id) and replayed; same id with other values -> VALIDATION on `request_id`.
- Arguments arrive as strings from the app. Hints drive coercion: `int`, `float`, `bool`, `date`, `datetime`
  (aware -> Cairo wall time), `time`, `list[...]`, `dict`, `Json` (a contract `json` param). Blank -> `None`.
  `X | None = UNSET` + `provided(...)` tells "not sent" from "sent null" (null clears). `aliases={"from": "from_date"}`
  maps wire names that are Python keywords.
- Raise from `services/studio/errors.py`: `StudioValidationError(msg, field=)`, `StudioGateError(problems)`,
  `StudioStaleError(fresh_wire_object)`, `StudioAlreadyDoneError(current)`, `StudioNotFoundError()`,
  `StudioNotPermittedError(msg)`. Frappe's own `PermissionError`, `DoesNotExistError`, `ValidationError`,
  `TimestampMismatchError` map too. Anything else is logged and answered as SERVER_ERROR; nothing leaks. A failure
  rolls the transaction back and the function returns `None` (the body then holds `error`, no `message`).

## Where things go
- Logic: `services/studio/<group>.py`. Lists: `services/studio/paging.py` (`page(...)` -> `{items, next}`,
  `changed_since(...)` -> `{items, deleted}` for `modified_since`).
- Wire shapes: `services/studio/wire/<thing>.py`, pure functions; every DB-to-wire name mapping lives only there.
  Per-object `actions`: `wire/actions.py` (`@register("Piece")`, then `actions_for("Piece", roles, row)`).
- Dates and times on the wire: `services/studio/timefmt.py` (`iso_dt`, `iso_date`, `hhmm`).
- Notifications: `notify.notify(event, users, title, body, doc, route)`; never raises.

## Tests (no bench)
```
cd <app repo> && python -m unittest discover -s jarz_social/tests -t .
```
- `tests/studio/_stub.py::FakeSite`: in-memory `get_all`, `db.*`, `get_doc`, cache, session, roles, Shadow/Live
  (`site.login(user, roles, mode)`, `site.add(doctype, **row)`, `site.error` = the envelope body).
- Every endpoint test ends with `assert_matches_shape(result, "group.function")` from
  `jarz_social.tests.studio.contract`; copy your group's fixtures there (they are the sample payloads). Errors:
  `assert_error_envelope(site.error, "NOT_PERMITTED")`.
- Test per endpoint: happy path, each role refused, Shadow refused (writes), validation, `STALE`/`NOT_FOUND`.
- Not covered by the stub (do on staging): real controllers and permissions, SQL, Redis expiry, `Deleted Document`.
