"""8KE-31: POST /api/upload stores one video file under data/<up-id>/ and starts the usual
ingest job on it. No ffmpeg, yt-dlp or model runs: the job thread is captured, not started."""
import json
import subprocess
import sys
import unittest
import warnings
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TypedDict, override
from unittest.mock import patch

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    from fastapi.testclient import TestClient

import serve


class _Identity(TypedDict):
    handle: str
    email: str
    is_admin: bool
    is_anonymous: bool


LEARNER: _Identity = {"handle": "auth-0b3f0c2e-8f0e-4c55-9d7c-3a1e2b4c5d6e", "email": "l@example.com",
                      "is_admin": False, "is_anonymous": False}
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64
WEBM = b"\x1a\x45\xdf\xa3" + b"\x00" * 64


class Captured:
    jobs = []

    def __init__(self, target=None, args=(), daemon=None):
        self.target, self.args = target, args

    def start(self):
        Captured.jobs.append(self)


class UploadTests(unittest.TestCase):
    @override
    def setUp(self):
        self.tmp = TemporaryDirectory()
        serve._jobs.clear()
        serve._ingest_mem.clear()
        Captured.jobs.clear()
        self.patches = [
            patch.object(serve, "DATA", Path(self.tmp.name)),
            patch.object(serve, "_db", None),
            patch.object(serve.threading, "Thread", Captured),
            patch.dict("os.environ", {"KEDU_INGEST_PER_DAY": "1", "KEDU_UPLOAD_MAX_MB": "1"}),
        ]
        for p in self.patches:
            p.start()
        self.client = TestClient(serve.app)

    @override
    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()
        serve._jobs.clear()
        serve._ingest_mem.clear()

    def _post(self, body, filename="talk.mp4", token="Bearer t", ctype="video/mp4", identity=LEARNER):
        headers = {"Content-Type": ctype, **({"Authorization": token} if token else {})}

        def identify(authorization):
            if not isinstance(authorization, str) or not authorization.startswith("Bearer "):
                raise serve.CloudUnavailable("cloud requires signing in")
            return identity
        with patch.object(serve, "_identify", side_effect=identify):
            return self.client.post(f"/api/upload?filename={filename}", content=body, headers=headers)

    def test_an_anonymous_upload_is_refused_before_anything_is_stored(self):
        r = self._post(MP4, token=None)
        self.assertEqual(r.status_code, 401)
        self.assertTrue(r.json()["signin"])
        self.assertEqual(list(Path(self.tmp.name).glob("up-*")), [])

    def test_an_upload_is_stored_under_its_hash_id_and_starts_ingest(self):
        r = self._post(MP4)
        self.assertEqual(r.status_code, 200, r.text)
        vid = r.json()["video"]
        self.assertRegex(vid, r"^up-[0-9a-f]{12}$")
        self.assertEqual((Path(self.tmp.name) / vid / "video.mp4").read_bytes(), MP4)
        self.assertEqual(len(Captured.jobs), 1)
        self.assertEqual(serve.ingest_status(vid)["state"], "running")
        self.assertEqual(list((Path(self.tmp.name) / ".uploads").iterdir()), [])

    def test_the_job_ingests_the_local_file_as_an_owned_upload(self):
        vid = self._post(MP4).json()["video"]
        with patch.object(serve, "_run_ingest") as run:
            Captured.jobs[0].target(*Captured.jobs[0].args)
        args, kwargs = run.call_args
        self.assertEqual(args[0], vid)
        self.assertTrue(args[1].endswith(f"{vid}/video.mp4"))
        self.assertEqual(kwargs, {"owner": LEARNER["handle"].removeprefix("auth-"), "source": "upload"})

    def test_the_same_file_from_two_people_is_two_videos(self):
        mine = self._post(MP4).json()["video"]
        other = {**LEARNER, "handle": "auth-ffffffff-8f0e-4c55-9d7c-3a1e2b4c5d6e"}
        theirs = self._post(MP4, identity=other).json()["video"]
        self.assertNotEqual(mine, theirs)

    def test_a_webm_is_accepted(self):
        self.assertEqual(self._post(WEBM, "t.webm", ctype="video/webm").status_code, 200)

    def test_a_wrong_extension_is_refused(self):
        self.assertEqual(self._post(MP4, "talk.avi").status_code, 415)

    def test_bytes_that_are_not_the_named_format_are_refused(self):
        r = self._post(b"<html>not a video</html>" * 4)
        self.assertEqual(r.status_code, 415)
        self.assertEqual(Captured.jobs, [])

    def test_a_mismatched_content_type_is_refused(self):
        self.assertEqual(self._post(MP4, ctype="text/html").status_code, 415)

    def test_an_oversized_upload_is_refused_and_not_kept(self):
        r = self._post(MP4 + b"\x00" * (1024 * 1024))
        self.assertEqual(r.status_code, 413)
        self.assertEqual(list(Path(self.tmp.name).glob("up-*")), [])
        self.assertEqual(Captured.jobs, [])

    def test_an_undeclared_oversized_stream_is_cut_off(self):
        """A generator body goes out chunked with no Content-Length, so only the running byte
        count can stop it — the guard a client lying about its size would hit."""
        def chunks():
            yield MP4
            for _ in range(20):
                yield b"\x00" * (128 * 1024)
        r = self._post(chunks())
        self.assertEqual(r.status_code, 413)
        self.assertEqual(list(Path(self.tmp.name).glob("up-*")), [])
        self.assertEqual(list((Path(self.tmp.name) / ".uploads").iterdir()), [])
        self.assertEqual(Captured.jobs, [])

    def test_a_file_refused_by_a_quota_race_is_not_left_behind(self):
        with patch.object(serve, "_ingest_quota_left", return_value=True), \
                patch.object(serve, "_claim_ingest", return_value="limit reached"):
            r = self._post(MP4)
        self.assertEqual(r.status_code, 429)
        self.assertEqual(list(Path(self.tmp.name).glob("up-*")), [])

    def test_uploads_share_the_daily_quota(self):
        codes = [self._post(MP4 + bytes([i])).status_code for i in range(3)]
        self.assertEqual(codes, [200, 429, 429])

    def test_upload_frames_are_clamped_for_non_admins_and_admins(self):
        for identity, expected in ((LEARNER, 8), ({**LEARNER, "is_admin": True}, serve.INGEST_MAX_FRAMES)):
            serve._ingest_mem.clear()
            with patch.object(serve, "_run_ingest") as run:
                vid = self._post(MP4 + bytes([1 if expected == 8 else 2]), identity=identity).json()["video"]
                Captured.jobs[-1].target(*Captured.jobs[-1].args)
                self.assertEqual(run.call_args.args[2], expected)
                self.assertEqual(vid.startswith("up-"), True)

    def test_an_upload_gets_no_public_share_page(self):
        vid = self._post(MP4).json()["video"]
        self.assertEqual(self.client.get(f"/v/{vid}").status_code, 404)

    def test_upload_output_is_served_only_for_upload_ids(self):
        vid = self._post(MP4).json()["video"]
        (Path(self.tmp.name) / vid / "concepts.json").write_text("[]")
        self.assertEqual(self.client.get(f"/api/upload/{vid}/concepts.json").json(), [])
        self.assertEqual(self.client.get(f"/api/upload/{vid}/video").content, MP4)
        self.assertEqual(self.client.get("/api/upload/kCc8FmEb1nY/concepts.json").status_code, 404)
        self.assertEqual(self.client.get(f"/api/upload/{vid}/frames.json").status_code, 404)


class IngestFileTests(unittest.TestCase):
    def test_file_mode_needs_an_upload_id(self):
        out = subprocess.run([sys.executable, "ingest.py", "--file", "x.mp4", "--id", "kCc8FmEb1nY"],
                             cwd=Path(__file__).resolve().parent.parent, capture_output=True, text=True)
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("--id up-", out.stderr)

    def test_file_mode_cuts_keyframes_without_touching_youtube(self):
        import ingest
        with TemporaryDirectory() as d:
            src = Path(d) / "talk.mp4"
            src.write_bytes(MP4)
            out = Path(d) / "up-0123456789ab"
            with patch.object(ingest, "duration_sec", return_value=30.0), \
                    patch.object(ingest, "extract_frames", return_value=[{"time": 0, "file": "f_000000.jpg"}]), \
                    patch.object(ingest, "publish_frames", return_value=0), \
                    patch.object(ingest, "run", side_effect=AssertionError("no subprocess")):
                done = ingest.ingest_file(src, "up-0123456789ab", out)
            self.assertEqual(done["frames"], 1)
            self.assertEqual(json.loads((out / "metadata.json").read_text())["source"], "upload")
            self.assertEqual(json.loads((out / "transcript.json").read_text()), [])
            self.assertTrue((out / "video.mp4").exists())


if __name__ == "__main__":
    unittest.main()
