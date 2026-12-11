"""Restructure C data migration (RESTRUCTURE_C_SPEC 4.4). Not in ``patches.txt``: run by hand, dry run first.

    bench --site <site> execute jarz_social.patches.restructure_c.run_language --kwargs "{'dry_run': True}"

Each step is its own function; ``run_language`` runs steps A and B and writes one report file.
"""

from jarz_social.patches.restructure_c.language_data import run_language, step_a_versions, step_b_captions  # noqa: F401
