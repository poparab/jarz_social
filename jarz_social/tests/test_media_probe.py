"""media_probe: MP4/MOV box parsing over fake ranged GETs. No site, no network."""

from __future__ import annotations

import struct
import unittest

from jarz_social.services import media_probe as mp

# ---- tiny MP4 builder --------------------------------------------------------

def box(typ: bytes, payload: bytes = b"") -> bytes:
	return struct.pack(">I4s", 8 + len(payload), typ) + payload


def fixed(v: float) -> int:
	return int(v * 65536)


def mvhd(timescale=1000, duration=10000, version=0) -> bytes:
	if version == 1:
		return box(b"mvhd", struct.pack(">B3xQQIQ", 1, 0, 0, timescale, duration) + b"\0" * 80)
	return box(b"mvhd", struct.pack(">B3xIIII", 0, 0, 0, timescale, duration) + b"\0" * 80)


def tkhd(w=1080, h=1920, rotation=0, version=0) -> bytes:
	m = {
		0: (0x10000, 0, 0, 0, 0x10000, 0),
		90: (0, 0x10000, 0, -0x10000, 0, 0),
		270: (0, -0x10000, 0, 0x10000, 0, 0),
	}[rotation]
	a, b, u, c, d, v = m
	matrix = struct.pack(">9i", a, b, 0, c, d, 0, 0, 0, 0x40000000)
	if version == 1:
		head = struct.pack(">B3xQQIIQ", 1, 0, 0, 1, 0, 0)
	else:
		head = struct.pack(">B3xIIIII", 0, 0, 0, 1, 0, 0)
	body = head + b"\0" * 8 + struct.pack(">hhhH", 0, 0, 0, 0) + matrix + struct.pack(">II", fixed(w), fixed(h))
	return box(b"tkhd", body)


def stsd(fourcc=b"avc1", transfer=None) -> bytes:
	visual = b"\0" * 6 + struct.pack(">H", 1) + b"\0" * 16 + struct.pack(">HH", 1080, 1920) + b"\0" * (78 - 28 - 4 + 4)
	visual = visual[:78].ljust(78, b"\0")
	children = b""
	if transfer is not None:
		children = box(b"colr", b"nclx" + struct.pack(">HHHB", 1, transfer, 1, 0))
	entry = struct.pack(">I4s", 8 + len(visual) + len(children), fourcc) + visual + children
	return box(b"stsd", struct.pack(">B3xI", 0, 1) + entry)


def stts(entries) -> bytes:
	body = struct.pack(">B3xI", 0, len(entries)) + b"".join(struct.pack(">II", c, d) for c, d in entries)
	return box(b"stts", body)


def mdhd(timescale=30000, duration=300000) -> bytes:
	return box(b"mdhd", struct.pack(">B3xIIII", 0, 0, 0, timescale, duration) + b"\0" * 4)


def hdlr(kind=b"vide") -> bytes:
	return box(b"hdlr", struct.pack(">B3xI4s", 0, 0, kind) + b"\0" * 12 + b"\0")


def trak(kind=b"vide", w=1080, h=1920, rotation=0, fourcc=b"avc1", transfer=None, deltas=((300, 1001),), tkhd_version=0) -> bytes:
	stbl = box(b"stbl", stsd(fourcc, transfer) + stts(list(deltas)))
	mdia = box(b"mdia", mdhd() + hdlr(kind) + box(b"minf", stbl))
	return box(b"trak", tkhd(w, h, rotation, tkhd_version) + mdia)


def moov(*traks, duration=10000, mvhd_version=0) -> bytes:
	return box(b"moov", mvhd(1000, duration, mvhd_version) + b"".join(traks))


def mp4(moov_bytes: bytes, moov_at_end=True, mdat_size=5000) -> bytes:
	ftyp = box(b"ftyp", b"isom" + b"\0\0\2\0" + b"isomiso2avc1mp41")
	mdat = box(b"mdat", b"\x11" * mdat_size)
	return ftyp + (mdat + moov_bytes if moov_at_end else moov_bytes + mdat)


def fake_fetch_for(blob: bytes, ranged=True, log=None):
	def fetch(url, start, end):
		if log is not None:
			log.append((start, end))
		total = len(blob)
		if not ranged:
			return 200, {"content-length": str(total)}, blob[: end - start + 1]
		end = min(end, total - 1)
		return 206, {"content-range": f"bytes {start}-{end}/{total}"}, blob[start : end + 1]

	return fetch


class TestParse(unittest.TestCase):
	def probe(self, blob, **kw):
		return mp.probe_video("https://x/v.mp4", fetch=fake_fetch_for(blob, **kw))

	def test_basic_fields_moov_at_end(self):
		blob = mp4(moov(trak(), duration=12500), moov_at_end=True)
		r = self.probe(blob)
		self.assertTrue(r["ok"], r)
		self.assertEqual((r["width"], r["height"]), (1080, 1920))
		self.assertEqual(r["duration_s"], 12.5)
		self.assertEqual(r["codec"], "avc1")
		self.assertEqual(r["size_bytes"], len(blob))
		self.assertTrue(r["moov_at_end"])
		self.assertFalse(r["hdr"])
		self.assertFalse(r["vfr"])
		self.assertAlmostEqual(r["fps"], 29.97, places=1)

	def test_moov_at_front(self):
		r = self.probe(mp4(moov(trak()), moov_at_end=False))
		self.assertTrue(r["ok"])
		self.assertFalse(r["moov_at_end"])

	def test_large_mdat_moov_fetched_by_range(self):
		blob = mp4(moov(trak(w=720, h=1280)), moov_at_end=True, mdat_size=3 * 1024 * 1024)
		log = []
		r = mp.probe_video("https://x/v.mp4", fetch=fake_fetch_for(blob, log=log))
		self.assertTrue(r["ok"], r)
		self.assertEqual((r["width"], r["height"]), (720, 1280))
		# head read + tail reads only; never the whole 3 MB mdat
		self.assertTrue(all(e - s < 1024 * 1024 + 1 for s, e in log))
		self.assertGreater(len(log), 1)

	def test_rotation_swaps_dimensions(self):
		r = self.probe(mp4(moov(trak(w=1920, h=1080, rotation=90))))
		self.assertEqual((r["width"], r["height"]), (1080, 1920))
		r = self.probe(mp4(moov(trak(w=1920, h=1080, rotation=270))))
		self.assertEqual((r["width"], r["height"]), (1080, 1920))

	def test_hdr_pq_and_hlg(self):
		r = self.probe(mp4(moov(trak(fourcc=b"hvc1", transfer=16))))
		self.assertEqual(r["codec"], "hvc1")
		self.assertIn("PQ", r["hdr"])
		r = self.probe(mp4(moov(trak(fourcc=b"hvc1", transfer=18))))
		self.assertIn("HLG", r["hdr"])

	def test_sdr_transfer_not_hdr(self):
		r = self.probe(mp4(moov(trak(transfer=1))))
		self.assertEqual(r["hdr"], "")

	def test_dolby_vision_flagged(self):
		r = self.probe(mp4(moov(trak(fourcc=b"dvh1"))))
		self.assertEqual(r["hdr"], "Dolby Vision")

	def test_vfr_detected(self):
		r = self.probe(mp4(moov(trak(deltas=((200, 1000), (80, 700), (20, 1500))))))
		self.assertTrue(r["vfr"])

	def test_cfr_with_single_tail_sample_is_not_vfr(self):
		r = self.probe(mp4(moov(trak(deltas=((299, 1001), (1, 1002))))))
		self.assertFalse(r["vfr"])

	def test_vfr_helper_within_tolerance(self):
		self.assertFalse(mp.vfr_from_stts([(100, 1000), (50, 1010)]))
		self.assertTrue(mp.vfr_from_stts([(100, 1000), (50, 1100)]))

	def test_audio_track_skipped_for_video_track(self):
		r = self.probe(mp4(moov(trak(kind=b"soun", w=0, h=0, fourcc=b"mp4a"), trak(w=540, h=960))))
		self.assertEqual((r["width"], r["height"]), (540, 960))

	def test_v1_boxes(self):
		r = self.probe(mp4(moov(trak(tkhd_version=1), duration=4000, mvhd_version=1)))
		self.assertTrue(r["ok"], r)
		self.assertEqual(r["duration_s"], 4.0)
		self.assertEqual((r["width"], r["height"]), (1080, 1920))

	def test_no_moov_is_error_not_raise(self):
		blob = box(b"ftyp", b"isom") + box(b"mdat", b"\0" * 100)
		r = self.probe(blob)
		self.assertFalse(r["ok"])
		self.assertIn("moov", r["error"])

	def test_audio_only_is_error(self):
		r = self.probe(mp4(moov(trak(kind=b"soun", w=0, h=0, fourcc=b"mp4a"))))
		self.assertFalse(r["ok"])

	def test_server_without_ranges_small_file_still_parses(self):
		r = self.probe(mp4(moov(trak()), moov_at_end=False), ranged=False)
		self.assertTrue(r["ok"], r)

	def test_server_without_ranges_large_file_is_clear_error(self):
		blob = mp4(moov(trak()), moov_at_end=True, mdat_size=2 * 1024 * 1024)
		r = self.probe(blob, ranged=False)
		self.assertFalse(r["ok"])
		self.assertIn("byte ranges", r["error"])

	def test_network_error_never_raises(self):
		def boom(url, s, e):
			raise ConnectionError("down")

		r = mp.probe_video("https://x/v.mp4", fetch=boom)
		self.assertFalse(r["ok"])
		self.assertIn("ConnectionError", r["error"])

	def test_http_404(self):
		r = mp.probe_video("https://x/v.mp4", fetch=lambda u, s, e: (404, {}, b""))
		self.assertFalse(r["ok"])
		self.assertIn("404", r["error"])

	def test_garbage_bytes(self):
		r = self.probe(b"\xff" * 64)
		self.assertFalse(r["ok"])


class TestCheckUrl(unittest.TestCase):
	def test_head_ok(self):
		r = mp.check_url("https://x/a.mp4", head=lambda u: (200, {"content-type": "video/mp4", "content-length": "99"}))
		self.assertTrue(r["ok"])
		self.assertEqual(r["content_type"], "video/mp4")
		self.assertEqual(r["size"], 99)

	def test_head_403_falls_back_to_ranged_get(self):
		calls = []

		def fetch(u, s, e):
			calls.append((s, e))
			return 206, {"content-type": "image/jpeg; charset=x", "content-range": "bytes 0-0/12345"}, b"x"

		r = mp.check_url("https://x/a.jpg", head=lambda u: (403, {}), fetch=fetch)
		self.assertEqual(calls, [(0, 0)])
		self.assertTrue(r["ok"])
		self.assertEqual(r["size"], 12345)
		self.assertEqual(r["content_type"], "image/jpeg")

	def test_head_exception_falls_back(self):
		def head(u):
			raise TimeoutError()

		r = mp.check_url("https://x/a.jpg", head=head, fetch=lambda u, s, e: (200, {"content-type": "image/jpeg"}, b"x"))
		self.assertTrue(r["ok"])

	def test_both_fail(self):
		r = mp.check_url("https://x/a.jpg", head=lambda u: (404, {}), fetch=lambda u, s, e: (404, {}, b""))
		self.assertFalse(r["ok"])
		self.assertEqual(r["status"], 404)

	def test_http_rejected_without_calls(self):
		r = mp.check_url("http://x/a.jpg", head=lambda u: self.fail("no call"))
		self.assertFalse(r["ok"])
		self.assertIn("https", r["error"])


if __name__ == "__main__":
	unittest.main()
