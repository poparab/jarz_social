"""Temporary compatibility route: the OLD Jarz Studio API (``/review/api/<path>``) answered by the new Studio.

Only paths that a script in the marketing repo really calls are carried (``compat/README.md``). Entry point:
``jarz_social.api.compat.dispatch``; everything below is plain service code, so the layering rule holds (nothing
here imports from ``jarz_social.api``).

* ``translate/``: pure functions, new DocType rows in, old JSON out (one module per kind of object).
* ``reads.py`` / ``writes.py`` / ``admin.py``: one handler per old path; they call the new services.
* ``table.py``: the path table. ``run.py``: auth, acting user, error shape.
"""
