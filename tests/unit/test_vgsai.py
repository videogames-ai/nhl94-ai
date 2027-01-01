"""The game side of the vgsai interface works without installing the SDK."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from nhl94_ai import integration as nhl94
from nhl94_ai.evaluation import external


def row(side, seed=42, goals=(3, 1), done=True):
    return {
        "local_controller": "classic",
        "fixture": "sabres-ducks",
        "opponent": "external",
        "side": side,
        "seed": seed,
        "goals": list(goals),
        "shots": [7, 4],
        "completed": done,
        "goal_difference": goals[side - 1] - goals[2 - side],
        "frames": 123,
        "rom_sha256": "a" * 64,
        "actions_sha256": "b" * 64,
        "external_actions_sha256": "c" * 64,
        "prepared_start_sha256": "d" * 64,
        "adapter_metadata": {"private": "SECRET"},
    }


class ControllerTests(unittest.TestCase):
    def frame(self, side, slot, period=0, phase="play"):
        return SimpleNamespace(
            number=8,
            side=side,
            phase=phase,
            observations={
                "puck_x": -3,
                "puck_y": 15,
                "puck_owner": slot,
                "slot": slot,
                "clock": 83,
                "period": period,
                "p1_x": -6,
                "p1_y": 4,
                "p2_5_x": 10,
                "p2_5_y": 22,
                "g1_x": 1,
                "g1_y": -248,
            },
        )

    def test_slot_ownership_orientation_and_lifecycle(self):
        for side, slot, x in [(1, 0, -6), (2, 10, 10), (1, 5, 1)]:
            with self.subTest(side=side):
                bot = Mock()
                bot.act.side_effect = [["C", "RIGHT"], ["C", "RIGHT"], []]
                controller = nhl94.Controller(bot, seed=17, side=side, ram={})
                controller.reset()
                pressed = controller.act(self.frame(side, slot))
                self.assertEqual(pressed, [0] * 7 + [1, 1] + [0] * 3)
                self.assertEqual(pressed, controller.act(self.frame(side, slot, period=1)))
                self.assertEqual(
                    controller.act(self.frame(side, -1, phase="intermission")), [0] * 12
                )
                controller.close()
                bot.reset.assert_called_once_with()
                bot.close.assert_called_once_with()
                first, second, final = (call.args[0] for call in bot.act.call_args_list)
                self.assertEqual(first.player.x, x)
                self.assertEqual((first.puck.x, first.puck.y, first.seed), (-3, 15, 17))
                self.assertTrue(first.has_puck)
                self.assertEqual(first.attacking_up, side == 1)
                self.assertEqual(second.attacking_up, side == 2)
                self.assertEqual(second.period, 2)
                self.assertIsNone(final.player)
                self.assertFalse(final.has_puck)
                self.assertEqual(final.phase, "intermission")

    def test_invalid_side_actions_and_agent_errors(self):
        bot = Mock()
        controller = nhl94.Controller(bot, seed=42, side=2, ram={})
        with self.assertRaises(ValueError):
            controller.act(self.frame(1, 0))
        for action in (None, "UP", [2], ["unknown"], ["LEFT", "RIGHT"], ["UP", "DOWN"]):
            with self.subTest(action=action), self.assertRaises((TypeError, ValueError)):
                nhl94.encode_buttons(action)
        bot.act.side_effect = RuntimeError("bad model")
        with self.assertRaisesRegex(RuntimeError, "bad model"):
            controller.act(self.frame(2, 10))

    def test_adapter_uses_game_owned_data_and_validates_protocol(self):
        with TemporaryDirectory() as tmp:
            names = ["puck_x", "puck_y", "period", "puck_owner"]
            for slot in ("p2", "p2_2", "p2_3", "p2_4", "p2_5", "g2"):
                names.extend((slot + "_x", slot + "_y"))
            path = Path(tmp) / "data.json"
            path.write_text(
                json.dumps(
                    {
                        "info": {
                            name: {"address": index, "type": ">i2"}
                            for index, name in enumerate(names)
                        }
                    }
                ),
                encoding="utf-8",
            )
            modules = {
                "videogames_ai.agent": SimpleNamespace(
                    load_agent=lambda ref: Mock(act=lambda obs: [])
                ),
                "nhl94_ai.evaluation.external": SimpleNamespace(BUTTONS=nhl94.BUTTONS),
                "nhl94_ai.game.genesis_match": SimpleNamespace(
                    RAM={"bench_control2": (200, ">i2"), "bench_clock": (201, ">u2")}
                ),
                "stable_retro.data": SimpleNamespace(get_file_path=lambda *_: str(path)),
            }
            with patch.dict("sys.modules", modules):
                kwargs = {"side": 2, "seed": 17, "config": "agent:MyAgent"}
                with self.assertRaises(RuntimeError):
                    nhl94.create(protocol_version=2, **kwargs)
                controller = nhl94.create(protocol_version=1, **kwargs)
                self.assertEqual(controller.ram["slot"], (200, ">i2"))
                self.assertEqual(controller.ram["g2_y"], (len(names) - 1, ">i2"))
                self.assertNotIn("p1_x", controller.ram)
                self.assertEqual(controller.act(self.frame(2, 10)), [0] * 12)


class MatchTests(unittest.TestCase):
    def test_sdk_keeps_its_interval_when_local_benchmark_defaults_change(self):
        options = dict(adapter="dummy:create", fixture="sabres-ducks", human=False)
        with patch("nhl94_ai.evaluation.external.run", side_effect=lambda args: args.frame_skip):
            self.assertEqual(nhl94._native(options, None), 4)
            self.assertEqual(nhl94._native(dict(options, frame_skip=1), None), 1)

    def evaluate(self, rows, **overrides):
        request = dict(
            protocol=1, game="nhl94", operation="benchmark", agent="agent:MyAgent", seed=42, pairs=1
        )
        request.update(overrides)

        def native(options, _record_dir):
            return dict(
                protocol="external-native-matches-v1",
                matches=rows,
                settings=dict(options, frame_skip=4),
            )

        with (
            patch.object(nhl94, "_native", side_effect=native),
            patch.object(nhl94, "version", return_value="test"),
        ):
            return nhl94.run(request)

    def test_agent_perspective_and_privacy(self):
        report = self.evaluate([row(1), row(2)])
        away, home = report["matches"]
        self.assertEqual([away["agent_side"], home["agent_side"]], ["away", "home"])
        self.assertEqual([away["score_for"], home["score_for"]], [1, 3])
        self.assertEqual(away["metrics"]["shots_for"], 4)
        self.assertEqual(report["settings"]["periods"], 3)
        self.assertNotIn("SECRET", json.dumps(report))

    def test_missing_side_and_incomplete_match(self):
        report = self.evaluate([row(1, done=False)], seconds=12)
        self.assertEqual(report["missing"], [{"agent_side": "home", "seed": 42}])
        self.assertFalse(report["matches"][0]["completed"])
        self.assertEqual(report["settings"]["mode"], "single-period")

    def test_human_assignment_and_quit(self):
        for number, side in enumerate(("home", "away"), 1):
            human = dict(row(number, done=False), local_controller="human", user_quit=True)
            result = self.evaluate([human], operation="play", human_side=side)
            self.assertEqual(result["human_side"], side)
            self.assertNotEqual(result["agent_side"], side)
            self.assertTrue(result["user_quit"])
            with self.assertRaises(ValueError):
                self.evaluate([dict(human, side=3 - number)], operation="play", human_side=side)

    def test_malformed_matches(self):
        for rows in (
            [row(1), row(1)],
            [row(2, 47)],
            [dict(row(2), goal_difference=12)],
            [dict(row(2), classic_side=1)],
            [dict(row(2), goals=[2])],
        ):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.evaluate(rows)

    def test_native_bridge_and_partial_report(self):
        def interrupted(args):
            self.assertEqual(args.adapter, "nhl94_ai.integration:create")
            self.assertEqual(args.adapter_config, "agent:MyAgent")
            self.assertEqual(args.side, "both")
            self.assertEqual(args.seconds, 30)
            report = dict(
                protocol="external-native-matches-v1",
                settings=vars(args),
                matches=[row(2, done=False)],
            )
            Path(args.output).write_text(json.dumps(report), encoding="utf-8")
            raise RuntimeError("incomplete")

        request = dict(
            protocol=1,
            game="nhl94",
            operation="benchmark",
            agent="agent:MyAgent",
            seed=42,
            pairs=1,
            seconds=30,
        )
        with patch.object(external, "run", side_effect=interrupted):
            result = nhl94.run(request)
            self.assertEqual(result["missing"], [{"seed": 42, "agent_side": "away"}])
        for change in (
            dict(game="wrong"),
            dict(protocol=2),
            dict(opponent="unknown"),
            dict(fixture="bad"),
            dict(seconds=301),
            dict(seed=2**32),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                nhl94.run({**request, **change})

    def test_native_report_protocol_and_settings(self):
        request = dict(
            protocol=1, game="nhl94", operation="benchmark", agent="agent:MyAgent", seed=42, pairs=1
        )
        with patch.object(nhl94, "_native", return_value={"protocol": "future"}):
            with self.assertRaisesRegex(ValueError, "protocol"):
                nhl94.run(request)
        with patch.object(
            nhl94,
            "_native",
            return_value={"protocol": "external-native-matches-v1", "settings": {}},
        ):
            with self.assertRaisesRegex(ValueError, "disagrees"):
                nhl94.run(request)

    def test_manifest_agrees_with_native_game(self):
        # The native test matrix uses Python 3.11+. The SDK also reads TOML on Python 3.10.
        try:
            import tomllib
        except ImportError:
            self.skipTest("Requires Python 3.11 for stdlib TOML")
        path = Path(__file__).resolve().parents[2] / "vgsai-game.toml"
        manifest = tomllib.loads(path.read_text(encoding="utf-8"))
        details = manifest["description"]
        self.assertEqual(manifest["id"], nhl94.GAME)
        self.assertEqual(manifest["version"], nhl94.__version__)
        self.assertEqual(details["environment"], nhl94.ENVIRONMENT)
        self.assertEqual(tuple(details["buttons"]), external.BUTTONS)
        self.assertEqual(set(details["fixtures"]), set(external.FIXTURES))
        self.assertEqual(set(details["observations"]), set(nhl94.Observation.__annotations__))
        self.assertIn(nhl94.OPPONENT, details["opponents"])
