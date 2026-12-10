"""All S3 work for Studio uploads and downloads (API_CONTRACT 1.8, 3.10). The only module that imports boto3.

Bucket name comes from ``Studio Settings.media_bucket``. AWS credentials come from site config only
(``studio_s3_access_key_id``, ``studio_s3_secret_access_key``, ``studio_s3_region``); never from a DocType,
never logged, never put in an error message. Callers (``media_api.py``) import this module as ``s3`` and the
tests replace it, so no test touches the network.
"""

from __future__ import annotations

import frappe

KEY_ID = "studio_s3_access_key_id"
SECRET = "studio_s3_secret_access_key"
REGION = "studio_s3_region"

_CLIENTS: dict = {}


class S3ConfigError(RuntimeError):
	"""Credentials, region, bucket or boto3 are missing. A server-side setup problem: the app sees SERVER_ERROR."""


class S3Error(Exception):
	"""S3 refused a call. ``code`` is S3's error code (``InvalidPart``, ``NoSuchUpload``, ...)."""

	def __init__(self, code: str, message: str = ""):
		super().__init__(message or code)
		self.code = code


def _conf(name: str) -> str:
	value = (frappe.conf.get(name) if getattr(frappe, "conf", None) else None) or ""
	return str(value).strip()


def bucket() -> str:
	name = str(frappe.get_cached_doc("Studio Settings").get("media_bucket") or "").strip()
	if not name:
		raise S3ConfigError("Studio Settings has no Media Bucket. Set media_bucket before uploads can work.")
	return name


def ensure_configured() -> None:
	"""Raise ``S3ConfigError`` naming what is missing; checked before an upload starts so no one uploads for nothing."""
	missing = [k for k in (KEY_ID, SECRET, REGION) if not _conf(k)]
	if missing:
		raise S3ConfigError("Site config is missing " + ", ".join(missing) + ". Add them to site_config.json.")
	bucket()
	_boto3()


def _boto3():
	try:
		import boto3
		from botocore.config import Config
	except ImportError:
		raise S3ConfigError("boto3 is not installed in this bench. Install the app requirements.") from None
	return boto3, Config


def _client():
	ensure_configured()
	key = (_conf(KEY_ID), _conf(SECRET), _conf(REGION))
	client = _CLIENTS.get(key)
	if client is None:
		boto3, Config = _boto3()
		client = boto3.client(
			"s3",
			region_name=key[2],
			aws_access_key_id=key[0],
			aws_secret_access_key=key[1],
			config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}, retries={"max_attempts": 3}),
		)
		_CLIENTS.clear()
		_CLIENTS[key] = client
	return client


def _code(exc) -> str:
	return str(((getattr(exc, "response", None) or {}).get("Error") or {}).get("Code") or "")


def _call(fn, **kwargs):
	"""Run one boto3 call; turn a botocore ClientError into ``S3Error`` (code only: no keys, no signed URLs)."""
	try:
		from botocore.exceptions import BotoCoreError, ClientError
	except ImportError:
		raise S3ConfigError("boto3 is not installed in this bench. Install the app requirements.") from None
	try:
		return fn(**kwargs)
	except ClientError as exc:
		raise S3Error(_code(exc) or "S3Error", "S3 refused the request.") from None
	except BotoCoreError:
		raise S3Error("S3Unreachable", "Could not reach S3.") from None


# ---- uploads ---------------------------------------------------------------------------------


def presign_put(key: str, content_type: str, expires: int) -> dict:
	"""One presigned PUT: ``{"method", "url", "headers"}``. The client must send exactly ``headers``."""
	client = _client()
	url = _call(
		client.generate_presigned_url,
		ClientMethod="put_object",
		Params={"Bucket": bucket(), "Key": key, "ContentType": content_type},
		ExpiresIn=int(expires),
		HttpMethod="PUT",
	)
	return {"method": "PUT", "url": url, "headers": {"Content-Type": content_type}}


def create_multipart(key: str, content_type: str) -> str:
	"""Start a multipart upload; returns S3's upload id."""
	client = _client()
	out = _call(client.create_multipart_upload, Bucket=bucket(), Key=key, ContentType=content_type)
	return out["UploadId"]


def presign_part(key: str, s3_upload_id: str, part_no: int, expires: int) -> str:
	client = _client()
	return _call(
		client.generate_presigned_url,
		ClientMethod="upload_part",
		Params={"Bucket": bucket(), "Key": key, "UploadId": s3_upload_id, "PartNumber": int(part_no)},
		ExpiresIn=int(expires),
		HttpMethod="PUT",
	)


def complete_multipart(key: str, s3_upload_id: str, parts: list[dict]) -> None:
	"""``parts``: ``[{"part_no": 1, "etag": "\\"abc\\""}]`` in part order."""
	client = _client()
	_call(
		client.complete_multipart_upload,
		Bucket=bucket(),
		Key=key,
		UploadId=s3_upload_id,
		MultipartUpload={"Parts": [{"PartNumber": int(p["part_no"]), "ETag": p["etag"]} for p in parts]},
	)


def abort_multipart(key: str, s3_upload_id: str) -> None:
	client = _client()
	_call(client.abort_multipart_upload, Bucket=bucket(), Key=key, UploadId=s3_upload_id)


def head(key: str) -> dict | None:
	"""``{"bytes", "content_type"}`` of the stored object, or None when it is not there."""
	client = _client()
	try:
		out = _call(client.head_object, Bucket=bucket(), Key=key)
	except S3Error as exc:
		if exc.code in ("404", "NoSuchKey", "NotFound"):
			return None
		raise
	return {"bytes": int(out.get("ContentLength") or 0), "content_type": out.get("ContentType")}


def put_object(key: str, body: bytes, content_type: str) -> None:
	"""Store ``body`` at ``key`` from the server (a file the app itself made, such as a TikTok-ready JPG)."""
	client = _client()
	_call(client.put_object, Bucket=bucket(), Key=key, Body=body, ContentType=content_type, CacheControl="public, max-age=31536000")


def delete(key: str) -> None:
	client = _client()
	_call(client.delete_object, Bucket=bucket(), Key=key)


# ---- downloads -------------------------------------------------------------------------------


def presign_get(key: str, expires: int, disposition: str | None = None) -> str:
	"""A presigned GET; ``disposition`` is the full Content-Disposition value (``attachment; filename="x.jpg"``)."""
	client = _client()
	params = {"Bucket": bucket(), "Key": key}
	if disposition:
		params["ResponseContentDisposition"] = disposition
	return _call(client.generate_presigned_url, ClientMethod="get_object", Params=params, ExpiresIn=int(expires))


def get_object(key: str, max_bytes: int) -> dict:
	"""``{"body", "content_type"}`` of the stored object. ``S3Error("TooLarge")`` when it is over ``max_bytes``
	(checked from the size S3 reports, before any byte is read); ``S3Error("NoSuchKey")`` when it is not there."""
	client = _client()
	out = _call(client.get_object, Bucket=bucket(), Key=key)
	if int(out.get("ContentLength") or 0) > int(max_bytes):
		raise S3Error("TooLarge", "The object is larger than the limit.")
	return {"body": out["Body"].read(), "content_type": out.get("ContentType")}
