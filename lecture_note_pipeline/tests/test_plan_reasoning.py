import base64
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from lecture_note_pipeline.alignment import (AlignmentChunk, ChunkAssignment,
    MAX_CANDIDATE_SLIDES, alignment_fingerprint, build_alignment_chunks,
    reconcile_chunks, select_candidate_slides)
from lecture_note_pipeline.chatgpt_auth import (ChatGPTPlanAuth, PlanCredentials, Registration,
    validate_callback, validate_id_token)
from lecture_note_pipeline.config import AlignmentConfig
from lecture_note_pipeline.errors import PlanAuthenticationError, ReasoningProviderError
from lecture_note_pipeline.models import (Slide, SlidesDocument, TranscriptDocument,
    TranscriptSegment)
from lecture_note_pipeline.providers import (ExplicitFallbackProvider, parse_model_catalog,
    parse_sse)


def b64(value):
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


class Response:
    def __init__(self, payload, ok=True):
        self.payload, self.ok = payload, ok
        self.status_code = 200 if ok else 400
    def json(self):
        return self.payload
    def raise_for_status(self):
        if not self.ok:
            raise RuntimeError("http")


class FakeStore:
    def __init__(self, value=None):
        self.value = value
    def load(self):
        return self.value
    def save(self, value):
        self.value = value
    def clear(self):
        self.value = None


class PlanReasoningTest(unittest.TestCase):
    def docs(self, segments=12):
        slides = SlidesDocument(fingerprint="slides", source_pdf="deck.pdf", source_sha256="x",
            sparse_text_threshold=24, slides=[Slide(slide_number=index, text=f"topic {index}",
                normalized_text=f"topic {index}", char_count=7, extraction_status="ok")
                for index in range(1, 17)])
        transcript = TranscriptDocument(fingerprint="transcript", language="hu",
            transcription_model="gpt-transcribe", window_seconds=90, overlap_seconds=2,
            audio_files=["audio.mp3"], audio_duration_s=segments * 10,
            segments=[TranscriptSegment(segment_id=f"seg_{index:04d}", source_audio="audio.mp3",
                window_index=index - 1, local_start_s=(index - 1) * 10, local_end_s=index * 10,
                start_s=(index - 1) * 10, end_s=index * 10, text=f"topic {index}")
                for index in range(1, segments + 1)])
        return slides, transcript

    def test_callback_state_and_registration_boundaries(self):
        with self.assertRaises(PlanAuthenticationError):
            validate_callback({"state": ["wrong"], "code": ["secret"]}, "right", None)
        self.assertEqual(validate_callback({"state": ["ok"], "code": ["secret"],
            "client_id": ["oaiapp_test"]}, "ok", None), ("secret", "oaiapp_test"))
        with self.assertRaises(PlanAuthenticationError):
            validate_callback({"state": ["ok"], "code": ["secret"],
                "client_id": ["other"]}, "ok", "saved")

    def test_jwt_signature_issuer_audience_expiry_and_nonce(self):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        numbers = key.public_key().public_numbers()
        integer = lambda value: value.to_bytes((value.bit_length() + 7) // 8, "big")
        header = b64(json.dumps({"alg": "RS256", "kid": "key"}).encode())
        claims = {"iss": "https://auth.openai.com", "aud": "client", "exp": int(time.time()) + 60,
                  "nonce": "nonce", "sub": "account"}
        body = b64(json.dumps(claims).encode())
        signed = f"{header}.{body}".encode("ascii")
        signature = key.sign(signed, padding.PKCS1v15(), hashes.SHA256())
        token = f"{header}.{body}.{b64(signature)}"
        session = SimpleNamespace(get=lambda url, timeout: Response(
            {"issuer": "https://auth.openai.com", "jwks_uri": "jwks"} if "well-known" in url else
            {"keys": [{"kid": "key", "n": b64(integer(numbers.n)),
                       "e": b64(integer(numbers.e))}]}))
        self.assertEqual(validate_id_token(token, "client", "nonce", session=session)["sub"], "account")
        with self.assertRaises(PlanAuthenticationError):
            validate_id_token(token, "client", "wrong", session=session)
        with self.assertRaises(PlanAuthenticationError):
            validate_id_token(token, "other", "nonce", session=session)

    def test_refresh_rotates_token_and_does_not_persist_plaintext(self):
        old = PlanCredentials("old-access", "old-refresh", "old-id", "client", "account",
            ("chatgpt.tokens.use.direct", "offline_access"), 1)
        store = FakeStore(old)
        session = SimpleNamespace(post=lambda *args, **kwargs: Response({"access_token": "new-access",
            "refresh_token": "new-refresh", "id_token": "new-id", "expires_in": 3600}))
        with tempfile.TemporaryDirectory() as folder, patch(
                "lecture_note_pipeline.chatgpt_auth.validate_id_token",
                return_value={"sub": "account"}):
            auth = ChatGPTPlanAuth(state_dir=Path(folder), store=store, session=session,
                                   clock=lambda: 100)
            auth._save_registration(Registration(host_id="host", client_id="client"))
            self.assertEqual(auth.access_token(interactive=False), "new-access")
            persisted = (Path(folder) / "registration.json").read_text(encoding="utf-8")
            self.assertNotIn("access", persisted)
            self.assertNotIn("refresh", persisted)
            self.assertEqual(store.value.refresh_token, "new-refresh")

    def test_model_catalog_shapes(self):
        self.assertEqual(parse_model_catalog({"models": [{"slug": "gpt-5.6-sol"}]}), ["gpt-5.6-sol"])
        self.assertEqual(parse_model_catalog({"data": [{"id": "b"}, {"id": "a"}]}), ["a", "b"])

    def test_sse_accepts_bytes_and_text_and_requires_completion(self):
        text, response = parse_sse([b'data: {"type":"response.output_text.delta","delta":"{\\"x\\":"}',
            'data: {"type":"response.output_text.delta","delta":"1}"}',
            'data: {"type":"response.completed","response":{"usage":{"total_tokens":2}}}'])
        self.assertEqual((text, response["usage"]["total_tokens"]), ('{"x":1}', 2))
        with self.assertRaises(ReasoningProviderError):
            parse_sse(['data: {"type":"response.incomplete","response":{}}'])
        with self.assertRaises(ReasoningProviderError):
            parse_sse(['data: {"type":"response.failed","response":{"error":{"code":"limit"}}}'])
        with self.assertRaises(ReasoningProviderError):
            parse_sse(['data: [DONE]'])

    def test_chunk_construction_overlap_and_bounds(self):
        slides, transcript = self.docs(20)
        config = AlignmentConfig(chunk_slides=8, slide_overlap=2, chunk_segments=9, segment_overlap=2)
        chunks = build_alignment_chunks(slides, transcript, config)
        self.assertGreater(len(chunks), 1)
        for left, right in zip(chunks, chunks[1:]):
            self.assertGreaterEqual(len(set(left.slide_numbers) & set(right.slide_numbers)), 2)
            self.assertEqual(len(set(left.segment_ids) & set(right.segment_ids)), 2)
        self.assertTrue(all(6 <= len(item.slide_numbers) <= 10 for item in chunks))
        self.assertTrue(all(item.candidate_trace["max_candidate_slides"] == MAX_CANDIDATE_SLIDES
                            for item in chunks))

    @staticmethod
    def anchors(values, scores=None):
        scores = scores or [10.0] * len(values)
        return [{"segment_id": f"seg_{index:04d}", "primary_slide": slide,
                 "primary_score": score,
                 "candidates": [{"slide_number": slide, "score": score,
                                  "relative_to_best": 1.0}]}
                for index, (slide, score) in enumerate(zip(values, scores), 1)]

    def test_candidate_recall_preserves_early_trajectory(self):
        candidates, trace = select_candidate_slides(
            self.anchors([2, 3, 3, 4, 4, 5, 5, 6]), range(1, 20))
        self.assertTrue(set(range(2, 7)).issubset(candidates))
        self.assertEqual(candidates, tuple(range(1, 8)))
        self.assertEqual(trace["candidate_layout"], "contiguous")

    def test_candidate_recall_preserves_repeated_late_anchor(self):
        candidates, trace = select_candidate_slides(
            self.anchors([14, 14, 8, 8, 2, 14, 11], [8, 15, 8, 19, 2.7, 12, 3]),
            range(1, 16))
        self.assertIn(14, candidates)
        self.assertNotIn(2, candidates)
        self.assertEqual(candidates, tuple(range(7, 16)))
        self.assertEqual(trace["candidate_layout"], "contiguous")
        self.assertEqual(trace["discarded_outliers"][0]["reason"], "isolated_weak_singleton")

    def test_candidate_recall_compact_cluster_gets_small_context(self):
        candidates, _trace = select_candidate_slides(
            self.anchors([7, 8, 8, 9, 9]), range(1, 20))
        self.assertEqual(candidates, (6, 7, 8, 9, 10))

    def test_candidate_recall_scattered_outliers_do_not_create_giant_span(self):
        candidates, trace = select_candidate_slides(
            self.anchors([2, 8, 14, 27, 41]), range(1, 50))
        self.assertLessEqual(len(candidates), MAX_CANDIDATE_SLIDES)
        self.assertLess(max(candidates) - min(candidates), 15)
        self.assertEqual(trace["candidate_layout"], "clustered")

    def test_candidate_cap_retains_repeated_strong_anchors(self):
        candidates, trace = select_candidate_slides(
            self.anchors([5, 5, 5, 15, 15, 15]), range(1, 20), max_candidates=4)
        self.assertIn(5, candidates)
        self.assertIn(15, candidates)
        self.assertTrue(trace["truncated"])
        self.assertEqual(len(candidates), 4)

    def test_sep29_anchor_trace_includes_previously_excluded_slides(self):
        early, _ = select_candidate_slides(
            self.anchors([2, 3, 3, 6, 8, 4, 4, 5, 5]), range(1, 16))
        late, _ = select_candidate_slides(
            self.anchors([14, 14, 8, 8, 2, 14, 11], [8.427, 14.992, 7.852,
                19.136, 2.674, 11.625, 3.079]), range(1, 16))
        self.assertTrue({2, 3, 4}.issubset(early))
        self.assertIn(14, late)
        self.assertTrue(len(early) <= MAX_CANDIDATE_SLIDES and len(late) <= MAX_CANDIDATE_SLIDES)

    def test_reconciliation_exactly_once_and_marks_boundary_conflict(self):
        _slides, transcript = self.docs(3)
        chunks = [AlignmentChunk(1, (1, 2), ("seg_0001", "seg_0002")),
                  AlignmentChunk(2, (1, 2), ("seg_0002", "seg_0003"))]
        responses = [[ChunkAssignment(segment_id="seg_0001", slide_number=1, status="aligned", rationale="a"),
                      ChunkAssignment(segment_id="seg_0002", slide_number=1, status="probable", rationale="left")],
                     [ChunkAssignment(segment_id="seg_0002", slide_number=2, status="probable", rationale="right"),
                      ChunkAssignment(segment_id="seg_0003", slide_number=2, status="aligned", rationale="b")]]
        records, conflicts = reconcile_chunks(chunks, responses, transcript)
        self.assertEqual([item.segment_ids[0] for item in records],
                         ["seg_0001", "seg_0002", "seg_0003"])
        self.assertEqual(records[1].status, "ambiguous")
        self.assertEqual(conflicts[0]["segment_id"], "seg_0002")

    def test_two_sided_continuity_can_break_one_level_confidence_tie(self):
        _slides, transcript = self.docs(3)
        chunks = [AlignmentChunk(1, (2, 3), ("seg_0001", "seg_0002")),
                  AlignmentChunk(2, (2, 3), ("seg_0002", "seg_0003"))]
        responses = [[ChunkAssignment(segment_id="seg_0001", slide_number=3,
                        status="aligned", rationale="before"),
                      ChunkAssignment(segment_id="seg_0002", slide_number=2,
                        status="aligned", rationale="isolated confidence")],
                     [ChunkAssignment(segment_id="seg_0002", slide_number=3,
                        status="probable", rationale="continuous evidence"),
                      ChunkAssignment(segment_id="seg_0003", slide_number=3,
                        status="aligned", rationale="after")]]
        records, _conflicts = reconcile_chunks(chunks, responses, transcript)
        self.assertEqual((records[1].slide_number, records[1].status), (3, "ambiguous"))

    def test_provider_is_part_of_alignment_fingerprint(self):
        slides, transcript = self.docs(2)
        self.assertNotEqual(alignment_fingerprint(slides, transcript, AlignmentConfig(), "chatgpt_plan"),
                            alignment_fingerprint(slides, transcript, AlignmentConfig(), "openai_api"))

    def test_paid_fallback_only_when_wrapper_is_explicitly_used(self):
        class Primary:
            def request(self, **kwargs):
                raise ReasoningProviderError("plan unavailable")
        class Fallback:
            def __init__(self): self.calls = 0
            def request(self, **kwargs):
                self.calls += 1
                return "ok", {}
        fallback = Fallback()
        with self.assertWarns(RuntimeWarning):
            result, usage = ExplicitFallbackProvider(Primary(), fallback).request()
        self.assertEqual((result, fallback.calls, usage["fallback_used"]), ("ok", 1, True))


if __name__ == "__main__":
    unittest.main()
