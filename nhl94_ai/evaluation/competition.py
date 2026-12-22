"""NHL94 competition timing and two-agent lockstep. No network or SDK dependency."""

from time import monotonic, sleep

import numpy as np

from nhl94_ai import __version__
from nhl94_ai.agents.control_rate import ControlRateLimit
from nhl94_ai.evaluation.human_recording import ram_hash, runtime_provenance

RULESETS = {"standard-v1": 4, "research-v1": 1}


def check_buttons(values):
    # The original three-button controller. START belongs to the period runner.
    if (not isinstance(values, list) or len(values) != 12
            or any(not isinstance(v, int) or isinstance(v, bool) or v not in (0, 1) for v in values)):
        raise ValueError("Expected twelve binary controller inputs")
    if (any(values[i] for i in (2, 3, 9, 10, 11))
            or values[4] and values[5] or values[6] and values[7]):
        raise ValueError("Competition actions allow A, B, C and non-opposing directions only")
    return np.array(values, dtype=np.int8)


class Competition:
    """The adapter owns the local agent. Its opponent is Classic or another peer."""

    def __init__(self, ruleset, classic=None, peer=None):
        if (classic is None) == (peer is None):
            raise ValueError("Specify exactly one competition opponent")
        if ruleset not in RULESETS or peer is not None and ruleset != "standard-v1":
            raise ValueError("Invalid competition ruleset")
        self.interval = RULESETS[ruleset]
        self.peer = peer
        self.classic = ControlRateLimit(classic, self.interval) if classic is not None else None
        self.left = self.calls = 0
        self.local = self.opponent = None
        self.next_frame = None

    def agree(self, message):
        if self.peer.exchange(message) != message:
            raise RuntimeError(f"Online {message['type']} mismatch. Match abandoned.")

    def start(self, job, rom, prepared):
        self.agree({
            "type": "start", "version": 1, "ruleset": job["ruleset"], "leg": job["leg"],
            "fixture": job["fixture"], "seed": job["seed"], "periods": job["periods"],
            "seconds": job["seconds"], "rom": rom, "start": prepared,
            "game_version": __version__, "runtime": runtime_provenance(),
        })

    def _remote(self, env, frame):
        checkpoint = {"type": "input", "frame": frame, "ram": ram_hash(env)}
        response = self.peer.exchange({**checkpoint, "buttons": self.local.tolist()})
        buttons = response.pop("buttons", None)
        number = response.get("frame")
        if not isinstance(number, int) or isinstance(number, bool) or response != checkpoint:
            raise RuntimeError(f"Online desync at native frame {frame}")
        return check_buttons(buttons)

    def inputs(self, adapter, env, frame, intermission, view):
        if intermission:
            self.left = 0
            if self.classic:
                self.classic.remaining = 0
            return np.zeros(12, dtype=np.int8), np.zeros(12, dtype=np.int8)
        if self.left == 0:
            self.local = check_buttons(adapter.action(env, "play", frame=frame).tolist())
            if self.peer:
                self.opponent = self._remote(env, frame)
            self.left = self.interval
            self.calls += 1
        if self.classic:
            # Advances held-frame timers even when the controller doesn't observe.
            self.opponent = self.classic.predict_frame(view, frame_skip=self.interval)[0]
        self.left -= 1
        return self.opponent, self.local

    def pace(self):
        # Wait only for remaining wall time. A slow network never moves the game clock.
        now = monotonic()
        if self.next_frame is None:
            self.next_frame = now
        self.next_frame = max(self.next_frame + 1 / 60, now - (self.interval - 1) / 60)
        if self.next_frame > now:
            sleep(self.next_frame - now)
