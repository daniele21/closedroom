from __future__ import annotations

import unittest
from unittest.mock import patch

from local_asr_server.meeting_detection import (
    ActivityObservation, CoreAudioInputObserver, MeetingSuggestionPolicy,
)


def active(*ids: str) -> ActivityObservation:
    return ActivityObservation("supported", frozenset(ids))


TEAMS = "com.microsoft.teams2"
ZOOM = "us.zoom.xos"


class MeetingDetectionTests(unittest.TestCase):
    def test_no_prompt_before_opt_in_or_debounce(self):
        policy = MeetingSuggestionPolicy()
        self.assertEqual(policy.observe(active(TEAMS), enabled=False, busy=False, now=0), [])
        self.assertEqual(policy.observe(active(TEAMS), enabled=True, busy=False, now=10), [])
        self.assertEqual(policy.observe(active(TEAMS), enabled=True, busy=False, now=13), [])
        self.assertEqual(len(policy.observe(active(TEAMS), enabled=True, busy=False, now=14)), 1)

    def test_ignored_call_cannot_reprompt_during_short_mute_or_rejoin(self):
        p = MeetingSuggestionPolicy()
        p.observe(active(TEAMS), enabled=True, busy=False, now=0)
        first = p.observe(active(TEAMS), enabled=True, busy=False, now=5)[0]
        self.assertFalse(p.resolve_action(first.candidate_id, "ignore", now=5))
        p.observe(active(), enabled=True, busy=False, now=10)
        self.assertEqual(p.observe(active(TEAMS), enabled=True, busy=False, now=20), [])
        self.assertEqual(p.observe(active(TEAMS), enabled=True, busy=False, now=40), [])
        p.observe(active(), enabled=True, busy=False, now=41)
        p.observe(active(), enabled=True, busy=False, now=67)
        self.assertEqual(p.observe(active(TEAMS), enabled=True, busy=False, now=68), [])
        self.assertEqual(len(p.observe(active(TEAMS), enabled=True, busy=False, now=73)), 1)

    def test_stale_or_duplicate_notification_cannot_start(self):
        p = MeetingSuggestionPolicy(end_grace_seconds=25)
        p.observe(active(ZOOM), enabled=True, busy=False, now=0)
        candidate = p.observe(active(ZOOM), enabled=True, busy=False, now=4)[0]
        self.assertTrue(p.resolve_action(candidate.candidate_id, "record", now=5))
        self.assertFalse(p.resolve_action(candidate.candidate_id, "record", now=5))
        self.assertFalse(p.resolve_action(candidate.candidate_id, "record", now=30))

    def test_busy_and_unknown_fail_closed(self):
        p = MeetingSuggestionPolicy()
        p.observe(active(TEAMS), enabled=True, busy=False, now=0)
        self.assertEqual(p.observe(ActivityObservation("unknown"), enabled=True, busy=False, now=5), [])
        # Missing evidence breaks initial confirmation, even when input resumes.
        self.assertEqual(p.observe(active(TEAMS), enabled=True, busy=False, now=6), [])
        self.assertEqual(len(p.observe(active(TEAMS), enabled=True, busy=False, now=10)), 1)
        self.assertEqual(p.observe(active("com.google.Chrome"), enabled=True, busy=False, now=15), [])
        already_recording = MeetingSuggestionPolicy()
        already_recording.observe(active(TEAMS), enabled=True, busy=True, now=0)
        self.assertEqual(already_recording.observe(active(TEAMS), enabled=True, busy=False, now=6), [])

    def test_failed_notification_retries_with_backoff_and_stops_after_acceptance(self):
        p = MeetingSuggestionPolicy()
        p.observe(active(TEAMS), enabled=True, busy=False, now=100)
        candidate = p.observe(active(TEAMS), enabled=True, busy=False, now=104)[0]
        self.assertEqual(p.begin_notification(candidate.candidate_id, now=104), 1)
        self.assertIsNone(p.begin_notification(candidate.candidate_id, now=105))
        self.assertTrue(p.finish_notification(candidate.candidate_id, 1, False, now=105))
        self.assertIsNone(p.begin_notification(candidate.candidate_id, now=119))
        self.assertEqual(p.begin_notification(candidate.candidate_id, now=120), 2)
        self.assertTrue(p.finish_notification(candidate.candidate_id, 2, True, now=120))
        self.assertIsNone(p.begin_notification(candidate.candidate_id, now=200))
        self.assertFalse(p.finish_notification(candidate.candidate_id, 2, False, now=121))

    def test_no_callback_times_out_then_bounded_retry_exhausts(self):
        p = MeetingSuggestionPolicy()
        p.observe(active(ZOOM), enabled=True, busy=False, now=10)
        candidate = p.observe(active(ZOOM), enabled=True, busy=False, now=14)[0]
        cid = candidate.candidate_id
        self.assertEqual(p.begin_notification(cid, now=14), 1)
        p.observe(active(ZOOM), enabled=True, busy=False, now=33)
        self.assertIsNone(p.begin_notification(cid, now=34))  # timeout; retry delayed
        self.assertFalse(p.finish_notification(cid, 1, True, now=35))
        self.assertIsNone(p.begin_notification(cid, now=48))
        p.observe(active(ZOOM), enabled=True, busy=False, now=45)
        self.assertEqual(p.begin_notification(cid, now=49), 2)
        self.assertTrue(p.finish_notification(cid, 2, False, now=50))
        p.observe(active(ZOOM), enabled=True, busy=False, now=64)
        self.assertEqual(p.begin_notification(cid, now=65), 3)
        self.assertTrue(p.finish_notification(cid, 3, False, now=66))
        p.observe(active(ZOOM), enabled=True, busy=False, now=89)
        self.assertIsNone(p.begin_notification(cid, now=90))

    def test_permission_denial_does_not_consume_attempt_or_repeat_suggestion(self):
        p = MeetingSuggestionPolicy()
        p.observe(active(TEAMS), enabled=True, busy=False, now=0)
        candidate = p.observe(active(TEAMS), enabled=True, busy=False, now=4)[0]
        self.assertEqual(candidate.notification_attempts, 0)  # OS permission denied
        self.assertEqual(p.observe(active(TEAMS), enabled=True, busy=False, now=10), [])
        self.assertEqual(p.begin_notification(candidate.candidate_id, now=10), 1)
        self.assertFalse(p.resolve_action(candidate.candidate_id, "ignore", now=11))
        self.assertIsNone(p.begin_notification(candidate.candidate_id, now=11))
        self.assertFalse(p.finish_notification(candidate.candidate_id, 1, True, now=12))

    def test_missing_evidence_breaks_unconfirmed_call(self):
        for gap in (active(), ActivityObservation("unknown"), ActivityObservation("unsupported")):
            with self.subTest(gap=gap):
                p = MeetingSuggestionPolicy()
                p.observe(active(TEAMS), enabled=True, busy=False, now=0)
                self.assertEqual(p.observe(gap, enabled=True, busy=False, now=5), [])
                self.assertEqual(p.observe(active(TEAMS), enabled=True, busy=False, now=6), [])
                self.assertEqual(len(p.observe(active(TEAMS), enabled=True, busy=False, now=10)), 1)

    def test_missing_scans_and_resume_do_not_revive_previous_call(self):
        p = MeetingSuggestionPolicy()
        p.observe(active(TEAMS), enabled=True, busy=False, now=0)
        self.assertEqual(p.observe(active(TEAMS), enabled=True, busy=False, now=15), [])
        first = p.observe(active(TEAMS), enabled=True, busy=False, now=20)[0]
        self.assertEqual(p.observe(active(TEAMS), enabled=True, busy=False, now=60), [])
        self.assertFalse(p.resolve_action(first.candidate_id, "record", now=60))
        second = p.observe(active(TEAMS), enabled=True, busy=False, now=65)[0]
        self.assertNotEqual(first.candidate_id, second.candidate_id)

    def test_brief_mute_blocks_start_and_retry_without_duplicate_offer(self):
        for gap in (active(), ActivityObservation("unknown")):
            p = MeetingSuggestionPolicy()
            p.observe(active(TEAMS), enabled=True, busy=False, now=0)
            first = p.observe(active(TEAMS), enabled=True, busy=False, now=5)[0]
            p.observe(gap, enabled=True, busy=False, now=10)
            self.assertFalse(p.resolve_action(first.candidate_id, "record", now=11))
            self.assertIsNone(p.begin_notification(first.candidate_id, now=11))
            self.assertEqual(p.observe(active(TEAMS), enabled=True, busy=False, now=15), [])
            self.assertTrue(p.resolve_action(first.candidate_id, "record", now=16))

    def test_only_exact_native_helpers_are_admitted(self):
        observer = CoreAudioInputObserver(audio=object())
        bad = ["com.microsoft.teams2.fake", "com.microsoft.teams2.helper.fake",
               "com.google.Chrome", "browser.webrtc", "com.microsoft.teams20"]
        with patch.object(observer, "_active_process_bundles", return_value=(bad, 0)):
            self.assertFalse(observer.scan().active_bundle_ids)
        for helper in ("com.microsoft.teams.helper", "com.microsoft.teams2.helper.Renderer"):
            with patch.object(observer, "_active_process_bundles", return_value=([helper], 0)):
                self.assertEqual(observer.scan().active_bundle_ids, {TEAMS})

    def test_native_call_wins_shared_slot_over_web_and_teams_aliases(self):
        p = MeetingSuggestionPolicy()
        web = "browser.webrtc"
        p.observe(active(web), enabled=True, busy=False, now=0)
        both = active(web, "com.microsoft.teams", TEAMS)
        self.assertEqual(p.observe(both, enabled=True, busy=False, now=5), [])
        offers = p.observe(both, enabled=True, busy=False, now=10)
        self.assertEqual([offer.bundle_id for offer in offers], [TEAMS])
        self.assertEqual(p.observe(active("com.microsoft.teams"), enabled=True, busy=False, now=15), [])
        self.assertTrue(p.resolve_action(offers[0].candidate_id, "record", now=16))

    def test_overlapping_native_signal_promotes_existing_browser_offer_once(self):
        p = MeetingSuggestionPolicy()
        web = "browser.webrtc"
        p.observe(active(web), enabled=True, busy=False, now=0)
        cid = p.observe(active(web), enabled=True, busy=False, now=5)[0].candidate_id
        self.assertEqual(p.begin_notification(cid, now=5), 1)
        self.assertTrue(p.finish_notification(cid, 1, True, now=6))
        for now in (10, 15, 20):
            self.assertEqual(p.observe(active(web, TEAMS), enabled=True, busy=False, now=now), [])
        self.assertEqual(p.active_candidate(cid, now=20).bundle_id, TEAMS)
        self.assertIsNone(p.begin_notification(cid, now=20))
        p.forget_browser()
        self.assertTrue(p.resolve_action(cid, "record", now=21))

    def test_browser_opt_out_revokes_grace_and_async_delivery(self):
        p = MeetingSuggestionPolicy()
        web = active("browser.webrtc")
        p.observe(web, enabled=True, busy=False, now=0)
        cid = p.observe(web, enabled=True, busy=False, now=5)[0].candidate_id
        self.assertEqual(p.begin_notification(cid, now=5), 1)
        p.forget_browser()
        self.assertFalse(p.finish_notification(cid, 1, True, now=6))
        self.assertFalse(p.resolve_action(cid, "record", now=6))

    def test_distinct_calls_never_share_notification_tokens(self):
        p = MeetingSuggestionPolicy()
        web = active("browser.webrtc")
        p.observe(web, enabled=True, busy=False, now=0)
        cid = p.observe(web, enabled=True, busy=False, now=5)[0].candidate_id
        p.observe(active(TEAMS), enabled=True, busy=False, now=10)
        offered = p.observe(active(TEAMS), enabled=True, busy=False, now=15)
        self.assertEqual(len(offered), 1)
        self.assertNotEqual(offered[0].candidate_id, cid)
        self.assertIsNone(p.active_candidate(cid, now=15))
        self.assertFalse(p.resolve_action(cid, "record", now=15))

    def test_two_native_calls_offer_one_at_a_time(self):
        p = MeetingSuggestionPolicy()
        both = active(TEAMS, ZOOM)
        p.observe(both, enabled=True, busy=False, now=0)
        offered = p.observe(both, enabled=True, busy=False, now=5)
        self.assertEqual([o.bundle_id for o in offered], [TEAMS])
        self.assertEqual(p.observe(both, enabled=True, busy=False, now=10), [])
        self.assertEqual([o.bundle_id for o in p.observe(active(ZOOM), enabled=True, busy=False, now=15)], [ZOOM])

    def test_generic_browser_session_never_claims_a_provider(self):
        p = MeetingSuggestionPolicy()
        web = active("browser.webrtc")
        self.assertEqual(p.observe(web, enabled=True, busy=False, now=0), [])
        self.assertEqual([c.bundle_id for c in p.observe(web, enabled=True, busy=False, now=5)],
                         ["browser.webrtc"])
        p.observe(web, enabled=True, busy=True, now=10)
        self.assertEqual(p.observe(web, enabled=True, busy=False, now=15), [])

    def test_detector_has_no_non_macos_success_fallback(self):
        observation = CoreAudioInputObserver().scan()
        self.assertIn(observation.capability, {"unsupported", "unknown", "supported"})
        if observation.capability != "supported":
            self.assertFalse(observation.active_bundle_ids)


if __name__ == "__main__":
    unittest.main()
