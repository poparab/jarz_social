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
- Contract v1.1: the script user (role V) may call every read except the personal ones. A call that is not `write=True` and not `personal=True` gets V added to its `roles` by the decorator, so a read never lists V; mark "mine" calls (my Today, Inbox, notifications, settings, hand-post list) `personal=True`. A write never gets V this way. `tests/studio/test_service_user_reads.py` walks every endpoint.
- `roles=`: Frappe role names; System Manager always passes; empty = any signed-in user. Guest -> UNAUTHENTICATED.
- `write=True`: refuses in Shadow mode (`SHADOW_MODE`, 423). Every POST that changes anything sets it.
- `shadow_ok=True` (with `write=True`): the call still runs in Shadow mode. Only for a write that changes the caller's own
  preferences or read marks and no Studio content (`session.help_seen`, `settings.set_my_notifications`,
  `notifications.mark_read`). It is still role-checked. `tests/studio/test_shadow_ok.py` pins the list.
- `idempotent=True`: the function must declare `request_id`. The first result is kept 24 h per (user, function,
  request_id) and replayed; same id with other values -> VALIDATION on `request_id`.
- Arguments arrive as strings from the app. Hints drive coercion: `int`, `float`, `bool`, `date`, `datetime`
  (aware -> Cairo wall time), `time`, `list[...]`, `dict`, `Json` (a contract `json` param). Blank -> `None`.
  `X | None = UNSET` + `provided(...)` tells "not sent" from "sent null" (null clears). `aliases={"from": "from_date"}`
  maps wire names that are Python keywords.
- Typed text keeps its words: on a `write=True` endpoint every string argument (nested ones too) goes through
  `services/studio/text.plain_deep` after coercion and before the idempotency hash, so `<Two words>` is stored as
  `‹Two words›` (Frappe's sanitiser would otherwise drop it). The same rule runs once on the body of every write route in
  `services/studio/compat/run.py`; reads are never altered, and services do not call it themselves.
- Raise from `services/studio/errors.py`: `StudioValidationError(msg, field=)`, `StudioGateError(problems)`,
  `StudioStaleError(fresh_wire_object)`, `StudioAlreadyDoneError(current)`, `StudioNotFoundError()`,
  `StudioNotPermittedError(msg)`. Frappe's own `PermissionError`, `DoesNotExistError`, `ValidationError`,
  `TimestampMismatchError` map too. Anything else is logged and answered as SERVER_ERROR; nothing leaks. A failure
  rolls the transaction back and the function returns `None` (the body then holds `error`, no `message`).

## Endpoint functions are never called from other server code
A refused call does a full `frappe.db.rollback()` (`_endpoint._fail`), which is right for a real request and wrong
inside someone else's transaction. So an endpoint function is only ever the entry point of a request. Jobs, hooks,
controllers and other services call the **services** (`services/studio/<group>.py`), which raise the
`Studio*Error` family and leave the transaction to their caller. `tests/studio/test_final_merge.py::TestLayering`
fails the build when a module under `services/` imports from `jarz_social.api`. (`error_for`, the exception to
envelope mapping that bulk services need, lives in `services/studio/errors.py`.)

## Lifecycle hooks, scheduling and rules
- Lifecycle hooks (`on_verdict_added`, `on_gate_check_added`, `on_version_added`, `on_read_filed`, `on_post_changed`)
  are called by the DocType controllers only, through `lifecycle.fire`. An API or service function never calls one:
  it saves the document and the controller does the rest (`tests/studio/test_lifecycle_hooks.py` checks it).
- After an approve or a slot is set, a dated Draft post moves Draft, Checked, Scheduled by itself:
  `scheduling.request` enqueues `scheduling.advance` as a background job (the pre-flight probes media over the network).
- Every number is a Studio Rule in `jarz_studio/seed/rules.json`; there is no in-code fallback, and
  `rules.seed_rules()` adds a missing key on migrate without touching an existing value.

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
