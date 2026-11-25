"""Studio Media (DATA_MODEL 4.3): one record per distinct file, built by the registry in ``context``."""

from __future__ import annotations


def build(src, ctx):
	docs = [dict(d) for d in ctx.media.docs.values()]
	return docs, []


def copy_manifest(docs: list[dict]) -> list[dict]:
	"""What the later copy job needs: every review-server file with the key it must be uploaded to."""
	return [
		{"legacy_id": d["legacy_id"], "server_path": d["_server_path"], "planned_s3_key": d["_planned_s3_key"], "kind": d["kind"]}
		for d in docs
		if d.get("storage") == "review_server"
	]
