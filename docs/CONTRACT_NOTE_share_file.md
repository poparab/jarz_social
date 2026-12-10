# Contract note: `share.file` (extension group, awaits the next contract bump)

`GET /api/method/jarz_social.api.studio.share.file?media_id=MED-...&purpose=download|view`

Returns the file's bytes, not the JSON envelope. Roles: the same as `media.download_link` (people, bot). A read: works in Shadow.

- `Content-Type`: the stored object's type (falls back to the file extension).
- `Content-Disposition`: `attachment; filename="<name>"` for `purpose=download` (default), `inline` for `view`.
- Why it exists: the web app needs a Blob for `navigator.share({files})` and for a real file download. CloudFront and S3 send no CORS header, so a browser cannot read the object itself; the same-origin endpoint can be read.
- Limit: the file goes through server memory, so it is capped at 250 MB; over that, `VALIDATION` on `media_id` and the app saves from `media.download_link` instead.
- Errors: the usual envelope (`NOT_FOUND`, `VALIDATION`, `NOT_PERMITTED`) with its HTTP status.
- Not in contract 1.13. Like `assistant`, it is listed in `EXTENSION_GROUPS` of `tests/studio/contract/coverage.py` until the contract folder in the marketing repo adds it (proposed: 1.14, `media.file`).
