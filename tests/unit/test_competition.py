"""Synthetic lockstep tests. No network, ROM, SDK or live account required."""

from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from nhl94_ai import integration
from nhl94_ai.evaluation import external
from nhl94_ai.evaluation.competition import Competition, check_buttons


def buttons(*indices):
    return [int(i in indices) for i in range(12)]


class CompetitionTests(TestCase):
    def setUp(self):
        self.adapter = Mock()
        self.adapter.action.return_value = np.array(buttons(4, 8), dtype=np.int8)
        self.env = Mock()
        self.env.get_ram.return_value = np.zeros(10, dtype=np.uint8)

    def test_classic_and_agent_share_native_frame_boundaries(self):
        for rules, step in (("standard-v1", 4), ("research-v1", 1)):
            classic = Mock()
            classic.predict_frame.return_value = np.array([buttons(6)])
            self.adapter.reset_mock()
            control = Competition(rules, classic=classic)
            for frame in range(60):
                remote, local = control.inputs(self.adapter, self.env, frame, False, frame)
                self.assertEqual(remote.tolist(), buttons(6))
                self.assertEqual(local.tolist(), buttons(4, 8))
            expected = list(range(0, 60, step))
            self.assertEqual(control.calls, len(expected))
            self.assertEqual([c.kwargs["frame"] for c in self.adapter.action.call_args_list], expected)
            self.assertEqual([c.args[0] for c in classic.predict_frame.call_args_list], expected)
            self.assertEqual(classic.advance_held_frame.call_count, 60 - len(expected))

    def test_hold_release_intermission_and_first_new_frame(self):
        peer = Mock()
        peer.exchange.side_effect = lambda msg: {**msg, "buttons": buttons(0) if msg["frame"] == 0 else buttons()}
        control = Competition("standard-v1", peer=peer)
        for frame in range(11):
            remote, local = control.inputs(self.adapter, self.env, frame, frame in (5, 6), None)
            self.assertEqual(remote.tolist(), buttons(0) if frame < 4 else buttons())
            self.assertEqual(local.tolist(), buttons() if frame in (5, 6) else buttons(4, 8))
        self.assertEqual([c.args[0]["frame"] for c in peer.exchange.call_args_list], [0, 4, 7])
        for call in peer.exchange.call_args_list:
            self.assertEqual(set(call.args[0]), {"type", "frame", "buttons", "ram"})

    def test_only_gameplay_buttons(self):
        for invalid in [buttons(2), buttons(3), buttons(9), buttons(4, 5), buttons(6, 7),
                        [0] * 11, [0] * 13, [True] * 12, [0.0] * 12, [2] * 12, "A", None]:
            with self.assertRaises(ValueError):
                check_buttons(invalid)

    def test_reject_mismatch_or_unusable_input(self):
        for update in ({"frame": 1}, {"frame": False}, {"ram": "wrong"}, {"extra": 1},
                       {"type": "finish"}, {"buttons": buttons(3)}, {"buttons": []}):
            peer = Mock()
            peer.exchange.side_effect = lambda msg, change=update: {**msg, **change}
            control = Competition("standard-v1", peer=peer)
            with self.assertRaises((ValueError, RuntimeError)):
                control.inputs(self.adapter, self.env, 0, False, None)
            self.assertEqual(control.calls, 0)
        peer.exchange.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            control.inputs(self.adapter, self.env, 0, False, None)
        self.env.step.assert_not_called()

    def test_check_start_and_end(self):
        peer = Mock()
        control = Competition("standard-v1", peer=peer)
        with self.assertRaises(ValueError):
            Competition("research-v1", peer=peer)
        job = dict(ruleset="standard-v1", leg=1, fixture="sabres-ducks", seed=10,
                   periods=3, seconds=300, agent="private")
        with patch("nhl94_ai.evaluation.competition.runtime_provenance",
                   return_value={"core_sha256": "a"}):
            peer.exchange.side_effect = lambda msg: {**msg, "core": "different"}
            with self.assertRaisesRegex(RuntimeError, "start mismatch"):
                control.start(job, "rom", "start")
            self.assertNotIn("agent", peer.exchange.call_args.args[0])
        peer.exchange.side_effect = lambda msg: {**msg, "goals": [1, 0]}
        with self.assertRaisesRegex(RuntimeError, "finish mismatch"):
            control.agree({"type": "finish", "goals": [0, 0]})

    def test_pair_order_reports_and_privacy(self):
        def match(job, *, peer):
            self.assertIsNotNone(peer)
            return dict(side=job["side"], seed=job["seed"], opponent="external",
                        agent_decisions=15, frames=60, completed=True, shots=[4, 3], goals=[1, 0],
                        actions_sha256="a", external_actions_sha256="b", rom_sha256="c", prepared_start_sha256="d",
                        goal_difference=1 if job["side"] == 1 else -1)
        for role in ("host", "guest"):
            with patch.object(external, "play_match", side_effect=match):
                request = dict(role=role, seed=10, agent="private:Bot", seconds=10)
                result = integration._pair(request, Mock())
            self.assertNotIn("private", str(result))
            expected = ["home", "away"] if role == "host" else ["away", "home"]
            self.assertEqual([m["agent_side"] for m in result["matches"]], expected)
            self.assertEqual(result["settings"]["decision_hz"], 15)
            for row in result["matches"]:
                self.assertEqual(row["score_for"], int(row["agent_side"] == "home"))
                self.assertEqual(row["agent_decisions"], 15)

    def test_native_frame_is_independent_from_callback_count(self):
        adapter = Mock(ram={}, metadata={})
        adapter.act.return_value = buttons(1)
        session = external.AdapterSession(adapter, 2)
        for frame in (0, 4, 8):
            session.action(self.env, "play", frame=frame)
        self.assertEqual(session.frames, 3)
        self.assertEqual([c.args[0].number for c in adapter.act.call_args_list], [0, 4, 8])
        session.close()
        adapter.close.assert_called_once()
