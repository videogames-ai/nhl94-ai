"""Exercise the policy using synthetic input, without a game installation."""

import unittest

from videogames_ai.agent import load_agent
from videogames_ai.project import defaults
from nhl94_ai.integration import Observation, Position, encode_buttons


class AgentTests(unittest.TestCase):
    def test_shoot_after_an_off_cycle_period_start(self):
        bot = load_agent(defaults()["agent"])
        self.addCleanup(bot.close)
        bot.reset()
        inputs = []
        for frame in (101, 105, 121):
            obs = Observation(frame=frame, seed=42, phase="play", side="home", period=2,
                              seconds=300, puck=Position(0, 170), player=Position(0, 170),
                              has_puck=True, attacking_up=True)
            inputs.append("C" in bot.act(obs))
        self.assertEqual(inputs, [True, False, True])

    def test_valid_actions(self):
        for side in ("home", "away"):
            bot = load_agent(defaults()["agent"])
            self.addCleanup(bot.close)
            bot.reset()
            for frame, player in enumerate((None, Position(5, 10), Position(0, 180))):
                obs = Observation(
                    frame=frame, seed=42, phase="play", side=side, period=1, seconds=300,
                    puck=Position(-12, 30), player=player, has_puck=frame == 2,
                    attacking_up=side == "home",
                )
                buttons = encode_buttons(bot.act(obs))
                self.assertEqual(len(buttons), 12)
