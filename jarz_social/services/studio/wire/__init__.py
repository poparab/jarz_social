"""Serializers: DB rows and docs -> the contract's wire shapes (API_CONTRACT section 2).

Every DB-name -> wire-name mapping lives here and nowhere else. Functions are pure: they take plain dicts
(or docs, which support ``.get``) plus anything they need already looked up, never the database.
"""
