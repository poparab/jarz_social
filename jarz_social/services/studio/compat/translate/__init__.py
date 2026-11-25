"""Pure translators: new DocType rows (plain dicts, as the importer's transforms build them) to the old JSON.

No ``frappe`` import in here, so the parity script can feed them the importer's output without a database.
Links in a row may be document names or migration ``Ref`` objects; ``Ctx`` turns them into old ids.
"""
