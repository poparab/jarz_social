"""Pure-Python probe of a remote MP4/MOV over ranged GETs (no ffprobe, no frappe).

``probe_video(url)`` never raises: it returns a dict with ``ok`` and, on failure,
``error``. It reads the top-level box headers with tiny ranged GETs (jumping over
``mdat``), then fetches only the ``moov`` box, wherever it sits (front or end of
file), and walks it for: duration (mvhd), width/height with rotation (tkhd matrix),
codec fourcc (stsd), HDR transfer characteristics (colr/nclx) and frame-time deltas
(stts) for variable frame rate. The file size comes from ``Content-Range``.

Also exposes ``check_url`` (HEAD, falling back to ``Range: bytes=0-0`` GET) which
mimics how Meta fetches a media URL.
"""

from __future__ import annotations

import struct
from collections.abc import Callable
from typing import Any

HEAD_BYTES = 1024 * 1024
MAX_MOOV_BYTES = 48 * 1024 * 1024
TIMEOUT = 25

H264_FOURCCS = ("avc1", "avc3")
HEVC_FOURCCS = ("hvc1", "hev1")
DOLBY_VISION_FOURCCS = ("dvh1", "dvhe")

# nclx transfer_characteristics (ISO/IEC 23091-2): 16 = SMPTE ST 2084 (PQ), 18 = ARIB STD-B67 (HLG)
HDR_TRANSFERS = {16: "PQ (HDR10)", 18: "HLG"}

# A frame-time delta this far (relative) from the dominant one counts as variable frame rate.
VFR_TOLERANCE = 0.02


class ProbeError(Exception):
	pass


# --------------------------------------------------------------------------- HTTP

Fetch = Callable[[str, int, int], "tuple[int, dict, bytes]"]


def http_fetch(url: str, start: int, end: int) -> tuple[int, dict, bytes]:
	"""Ranged GET returning (status, lower-cased headers, up to end-start+1 bytes)."""
	import requests

	want = end - start + 1
	resp = requests.get(
		url,
		headers={"Range": f"bytes={start}-{end}", "User-Agent": "facebookexternalua"},
		stream=True,
		timeout=TIMEOUT,
		allow_redirects=True,
	)
	try:
		body = b""
		for chunk in resp.iter_content(chunk_size=65536):
			body += chunk
			if len(body) >= want:
				break
		headers = {k.lower(): v for k, v in resp.headers.items()}
		return resp.status_code, headers, body[:want]
	finally:
		resp.close()


def http_head(url: str) -> tuple[int, dict]:
	import requests

	resp = requests.head(
		url,
		headers={"User-Agent": "facebookexternalua"},
		timeout=TIMEOUT,
		allow_redirects=True,
	)
	return resp.status_code, {k.lower(): v for k, v in resp.headers.items()}


def check_url(url: str, head: Callable[[str], Any] | None = None, fetch: Fetch | None = None) -> dict:
	"""How Meta fetches: HEAD first, then a 1-byte ranged GET. Never raises.

	Returns {ok, status, content_type, size, error}. ``ok`` means 200/206 reached.
	"""
	head = head or http_head
	fetch = fetch or http_fetch
	result = {"ok": False, "status": None, "content_type": "", "size": None, "error": ""}
	if not str(url or "").lower().startswith("https://"):
		result["error"] = "the link is not https"
		return result
	try:
		status, headers = head(url)
		if status in (200, 206):
			return _url_result(status, headers)
		result["status"] = status
	except Exception as e:  # network error on HEAD -> try the ranged GET
		result["error"] = f"{type(e).__name__}"
	try:
		status, headers, _body = fetch(url, 0, 0)
	except Exception as e:
		result["error"] = f"{type(e).__name__}: {str(e)[:120]}"
		return result
	if status in (200, 206):
		return _url_result(status, headers)
	result["status"] = status
	result["error"] = f"the server answered HTTP {status}"
	return result


def _url_result(status: int, headers: dict) -> dict:
	size = _total_from_headers(headers)
	return {
		"ok": True,
		"status": status,
		"content_type": (headers.get("content-type") or "").split(";")[0].strip().lower(),
		"size": size,
		"error": "",
	}


def _total_from_headers(headers: dict) -> int | None:
	cr = headers.get("content-range") or ""
	if "/" in cr:
		total = cr.rsplit("/", 1)[1].strip()
		if total.isdigit():
			return int(total)
	cl = headers.get("content-length")
	if cl and str(cl).isdigit():
		return int(cl)
	return None


# ---------------------------------------------------------------------- reader


class RangeReader:
	def __init__(self, url: str, fetch: Fetch | None = None):
		self.url = url
		self.fetch = fetch or http_fetch
		self.size: int | None = None
		self.ranged = True
		self._head = b""
		status, headers, body = self.fetch(url, 0, HEAD_BYTES - 1)
		if status == 206:
			self.size = _total_from_headers(headers)
		elif status == 200:
			# server ignored Range: we only hold the head of the file
			self.ranged = False
			self.size = _total_from_headers(headers)
		else:
			raise ProbeError(f"the server answered HTTP {status}")
		self._head = body
		if self.size is None:
			self.size = len(body)

	def read(self, start: int, length: int) -> bytes:
		if start >= self.size:
			return b""
		length = min(length, self.size - start)
		if start + length <= len(self._head):
			return self._head[start : start + length]
		if not self.ranged:
			raise ProbeError("the server does not support byte ranges")
		status, _h, body = self.fetch(self.url, start, start + length - 1)
		if status != 206:
			raise ProbeError(f"the server answered HTTP {status} to a ranged read")
		return body


# ------------------------------------------------------------------- box parsing


def iter_boxes(data: bytes, start: int = 0, end: int | None = None):
	"""Yield (type, payload_start, payload_end) for the boxes in data[start:end]."""
	end = len(data) if end is None else min(end, len(data))
	pos = start
	while pos + 8 <= end:
		size, typ = struct.unpack_from(">I4s", data, pos)
		header = 8
		if size == 1:
			if pos + 16 > end:
				return
			size = struct.unpack_from(">Q", data, pos + 8)[0]
			header = 16
		elif size == 0:
			size = end - pos
		if size < header:
			return
		box_end = min(pos + size, end)
		yield typ.decode("latin-1"), pos + header, box_end
		pos += size


def _child(data: bytes, start: int, end: int, name: str):
	for typ, s, e in iter_boxes(data, start, end):
		if typ == name:
			return s, e
	return None


def _path(data: bytes, start: int, end: int, *names: str):
	cur = (start, end)
	for n in names:
		cur = _child(data, cur[0], cur[1], n)
		if cur is None:
			return None
	return cur


def _parse_mvhd(data: bytes, s: int) -> tuple[int, int]:
	version = data[s]
	if version == 1:
		timescale, duration = struct.unpack_from(">IQ", data, s + 4 + 8 + 8)
	else:
		timescale, duration = struct.unpack_from(">II", data, s + 4 + 4 + 4)
	return timescale, duration


def _parse_mdhd(data: bytes, s: int) -> tuple[int, int]:
	return _parse_mvhd(data, s)  # same layout up to timescale/duration


def _parse_tkhd(data: bytes, s: int) -> dict:
	version = data[s]
	matrix_at = s + (52 if version == 1 else 40)
	m = struct.unpack_from(">9i", data, matrix_at)
	w_at = matrix_at + 36
	w, h = struct.unpack_from(">II", data, w_at)
	width, height = w / 65536.0, h / 65536.0
	a, b, c, d = m[0], m[1], m[3], m[4]
	rotation = 0
	if a == 0 and d == 0 and b and c:
		rotation = 90 if b > 0 else 270
		width, height = height, width
	elif a < 0 and d < 0:
		rotation = 180
	return {"width": int(round(width)), "height": int(round(height)), "rotation": rotation}


def _parse_stts(data: bytes, s: int) -> list[tuple[int, int]]:
	count = struct.unpack_from(">I", data, s + 4)[0]
	out = []
	pos = s + 8
	for _ in range(min(count, 5_000_000)):
		if pos + 8 > len(data):
			break
		out.append(struct.unpack_from(">II", data, pos))
		pos += 8
	return out


def _parse_stsd(data: bytes, s: int, e: int) -> dict:
	"""First sample entry: fourcc, and colr/nclx transfer characteristics."""
	info: dict[str, Any] = {"codec": "", "transfer": None, "primaries": None}
	entry = s + 8  # version/flags + entry_count
	if entry + 8 > e:
		return info
	size, fourcc = struct.unpack_from(">I4s", data, entry)
	info["codec"] = fourcc.decode("latin-1")
	entry_end = min(entry + size, e) if size else e
	child_start = entry + 8 + 78  # box header + VisualSampleEntry fixed fields
	for typ, cs, ce in iter_boxes(data, child_start, entry_end):
		if typ == "colr" and data[cs : cs + 4] == b"nclx" and cs + 10 <= ce:
			primaries, transfer, _matrix = struct.unpack_from(">HHH", data, cs + 4)
			info["primaries"], info["transfer"] = primaries, transfer
	return info


def vfr_from_stts(entries: list[tuple[int, int]]) -> bool:
	"""True when frame times deviate >2% from the dominant delta.

	A lone trailing sample (the usual rounding tail) is ignored.
	"""
	rows = [(c, d) for c, d in entries if c > 0 and d > 0]
	if len(rows) > 1 and rows[-1][0] == 1:
		rows = rows[:-1]
	if len(rows) < 2:
		return False
	dominant = max(rows, key=lambda r: r[0])[1]
	return any(abs(d - dominant) / dominant > VFR_TOLERANCE for _c, d in rows)


def parse_moov(data: bytes, start: int = 0, end: int | None = None) -> dict:
	"""Parse a moov payload (data[start:end] excludes the moov header)."""
	end = len(data) if end is None else end
	out: dict[str, Any] = {
		"duration_s": None, "width": None, "height": None, "rotation": 0, "codec": "",
		"transfer": None, "hdr": "", "vfr": False, "fps": None,
	}
	mv = _child(data, start, end, "mvhd")
	movie_duration = None
	if mv:
		ts, dur = _parse_mvhd(data, mv[0])
		if ts:
			movie_duration = dur / ts
	for typ, ts_, te in iter_boxes(data, start, end):
		if typ != "trak":
			continue
		mdia = _child(data, ts_, te, "mdia")
		if not mdia:
			continue
		hdlr = _child(data, mdia[0], mdia[1], "hdlr")
		if not hdlr or data[hdlr[0] + 8 : hdlr[0] + 12] != b"vide":
			continue
		tk = _child(data, ts_, te, "tkhd")
		if tk:
			dims = _parse_tkhd(data, tk[0])
			out.update(width=dims["width"], height=dims["height"], rotation=dims["rotation"])
		stbl = _path(data, mdia[0], mdia[1], "minf", "stbl")
		track_ts = None
		track_dur = None
		md = _child(data, mdia[0], mdia[1], "mdhd")
		if md:
			track_ts, track_dur = _parse_mdhd(data, md[0])
		if stbl:
			sd = _child(data, stbl[0], stbl[1], "stsd")
			if sd:
				info = _parse_stsd(data, sd[0], sd[1])
				out["codec"] = info["codec"]
				out["transfer"] = info["transfer"]
				if info["transfer"] in HDR_TRANSFERS:
					out["hdr"] = HDR_TRANSFERS[info["transfer"]]
				elif info["codec"] in DOLBY_VISION_FOURCCS:
					out["hdr"] = "Dolby Vision"
			st = _child(data, stbl[0], stbl[1], "stts")
			if st:
				entries = _parse_stts(data, st[0])
				out["vfr"] = vfr_from_stts(entries)
				frames = sum(c for c, _d in entries)
				total = sum(c * d for c, d in entries)
				if total and track_ts:
					out["fps"] = round(frames * track_ts / total, 2)
		if track_ts and track_dur and movie_duration is None:
			movie_duration = track_dur / track_ts
		break
	out["duration_s"] = round(movie_duration, 3) if movie_duration is not None else None
	return out


# ------------------------------------------------------------------------- probe


def probe_video(url: str, fetch: Fetch | None = None) -> dict:
	"""Probe a remote MP4/MOV. Never raises. See module docstring."""
	result: dict[str, Any] = {"ok": False, "error": "", "size_bytes": None, "moov_at_end": False}
	try:
		reader = RangeReader(url, fetch)
		result["size_bytes"] = reader.size
		off = 0
		mdat_off = None
		moov = None
		for _ in range(256):
			if off >= reader.size:
				break
			hdr = reader.read(off, 16)
			if len(hdr) < 8:
				break
			size, typ = struct.unpack_from(">I4s", hdr, 0)
			header = 8
			if size == 1 and len(hdr) >= 16:
				size = struct.unpack_from(">Q", hdr, 8)[0]
				header = 16
			elif size == 0:
				size = reader.size - off
			if size < header:
				raise ProbeError("the file is damaged (bad box size)")
			if typ == b"mdat" and mdat_off is None:
				mdat_off = off
			if typ == b"moov":
				if size > MAX_MOOV_BYTES:
					raise ProbeError("the file index (moov) is unreasonably large")
				moov = (off, header, size)
				break
			off += size
		if moov is None:
			raise ProbeError("no video index (moov) found: this does not look like an MP4 or MOV file")
		m_off, m_header, m_size = moov
		payload = reader.read(m_off + m_header, m_size - m_header)
		if len(payload) < m_size - m_header:
			raise ProbeError("the file ended before its index (moov) finished")
		info = parse_moov(payload)
		result["moov_at_end"] = mdat_off is not None and m_off > mdat_off
		result.update(info)
		if not info.get("width") or not info.get("codec"):
			raise ProbeError("no video track found in this file")
		result["ok"] = True
	except ProbeError as e:
		result["error"] = str(e)
	except Exception as e:  # network / parse: never raise
		result["error"] = f"{type(e).__name__}: {str(e)[:160]}"
	return result
