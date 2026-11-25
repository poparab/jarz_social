"""People look-up for the serializers: person key or login to ``PersonRef``, without touching the database.

``People`` is built once per request from the Studio Person rows (see ``services/studio/load.py``). A key or
login nobody knows still gets a ref (its own text as the name), so a serializer never fails on an old row.
"""

from __future__ import annotations

from jarz_social.services.studio.wire.person import CLAUDE_KEY, claude_ref, person_ref


class People:
	def __init__(self, rows=()):
		self._by_key: dict[str, dict] = {}
		self._by_user: dict[str, dict] = {}
		self.must_rate: list[str] = []  # keys of enabled people with must_rate, in sort order
		for r in sorted(rows, key=lambda r: (r.get("sort_order") or 0, str(r.get("person_key") or ""))):
			ref = person_ref(r)
			if not ref["key"]:
				continue
			self._by_key[ref["key"]] = ref
			if r.get("user"):
				self._by_user[r["user"]] = ref
			if r.get("must_rate") and r.get("enabled", 1):
				self.must_rate.append(ref["key"])

	def key(self, key):
		"""``PersonRef`` of a person key (``claude`` is Claude), or None for a blank key."""
		if not key:
			return None
		if key == CLAUDE_KEY:
			return claude_ref()
		return self._by_key.get(key) or {"key": key, "full_name": key}

	def user(self, user):
		"""``PersonRef`` of a login, or None for a blank login; a login with no Person row is shown by its login."""
		if not user:
			return None
		return self._by_user.get(user) or {"key": user, "full_name": user}

	def refs(self, keys):
		return [self.key(k) for k in keys if k]

	def position(self, key) -> int:
		"""Place of a person in the sort order (unknown keys last)."""
		keys = list(self._by_key)
		return keys.index(key) if key in keys else len(keys)

	def key_of_user(self, user):
		ref = self._by_user.get(user)
		return ref["key"] if ref else None
