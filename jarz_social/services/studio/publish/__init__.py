"""The one safe place that posts Jarz content (see README.md in this folder).

``publisher.py`` talks to Meta; this package decides whether, when and who: the refusal checks, the host guard,
the resume-after-crash decision, the scheduler tick selection, the late-slot rule, hand-post detection and the
notifications. Everything that decides is pure and unit-tested without a site; the Frappe glue is thin.
"""
