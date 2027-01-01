"""Optional vgsai bridge. Import the SDK only when the external controller is requested."""

import argparse
import json
import os
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from importlib.metadata import version
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory

from nhl94_ai import __version__

GAME = "nhl94"
ENVIRONMENT = "NHL94-Genesis-v0"
OPPONENT = "classic-v1"
DEFAULT_FIXTURE = "sabres-ducks"
BUTTONS = ("B", "A", "MODE", "START", "UP", "DOWN", "LEFT", "RIGHT", "C", "Y", "X", "Z")
INSTALL = "Install the NHL94 dependencies and import your own compatible Genesis ROM."


@dataclass(frozen=True)
class Position:
    x: int
    y: int


@dataclass(frozen=True)
class Observation:
    frame: int
    seed: int
    phase: str
    side: str
    period: int
    seconds: int
    puck: Position
    player: Position | None
    has_puck: bool
    attacking_up: bool


def encode_buttons(buttons: Sequence[str]) -> list[int]:
    if isinstance(buttons, (str, bytes)) or not isinstance(buttons, Sequence):
        raise TypeError("Return a sequence of button names, for example ['UP']")
    for name in buttons:
        if not isinstance(name, str) or name not in BUTTONS:
            raise ValueError(f"Invalid NHL94 button {name!r}")
    pressed = set(buttons)
    if {"LEFT", "RIGHT"} <= pressed or {"UP", "DOWN"} <= pressed:
        raise ValueError("Cannot press opposite directions simultaneously")
    return [int(name in pressed) for name in BUTTONS]


def _position_keys(side: int) -> dict[int, str]:
    # Match the game package's six physical slots per team, goalies last.
    base = (side - 1) * 6
    names = [f"p{side}", *(f"p{side}_{i}" for i in range(2, 6)), f"g{side}"]
    return dict(enumerate(names, start=base))


def _fields(side: int, slots: Mapping[int, str]) -> dict:
    from stable_retro.data import get_file_path

    from nhl94_ai.game.genesis_match import RAM

    path = get_file_path(ENVIRONMENT, "data.json")
    if not path:
        raise RuntimeError(f"Missing {ENVIRONMENT} integration data. {INSTALL}")
    fields = json.loads(Path(path).read_text(encoding="utf-8"))["info"]
    keys = ["puck_owner", "puck_x", "puck_y", "period"]
    keys.extend(f"{name}_{axis}" for name in slots.values() for axis in ("x", "y"))
    return {
        "slot": RAM[f"bench_control{side}"],
        "clock": RAM["bench_clock"],
        **{key: (fields[key]["address"], fields[key]["type"]) for key in keys},
    }


class Controller:
    """One protocol-v1 controller. The native session owns reset and close."""

    def __init__(self, agent, seed: int, side: int, ram: dict):
        self.agent = agent
        self.seed = seed
        self.side = side
        self.ram = ram
        self.slots = _position_keys(side)
        self.metadata = {"name": type(agent).__name__}

    def reset(self):
        self.agent.reset()

    def act(self, frame) -> list[int]:
        if frame.side != self.side:
            raise ValueError("Controller assignment changed during a match")
        data = frame.observations
        prefix = self.slots.get(data["slot"])
        player = Position(data[f"{prefix}_x"], data[f"{prefix}_y"]) if prefix else None
        obs = Observation(
            frame=frame.number,
            seed=self.seed,
            phase=frame.phase,
            side="home" if self.side == 1 else "away",
            period=data["period"] + 1,
            seconds=data["clock"],
            puck=Position(data["puck_x"], data["puck_y"]),
            player=player,
            has_puck=player is not None and data["slot"] == data["puck_owner"],
            attacking_up=(self.side == 1) == (data["period"] % 2 == 0),
        )
        return encode_buttons(self.agent.act(obs))

    def close(self):
        self.agent.close()


def create(*, protocol_version, side, seed, config):
    """Factory invoked by nhl94 external. Config carries the agent import reference."""
    from nhl94_ai.evaluation.external import BUTTONS as native_buttons

    if protocol_version != 1 or tuple(native_buttons) != BUTTONS or side not in (1, 2):
        raise RuntimeError("Unsupported NHL94 controller protocol, button layout or side")
    from videogames_ai.agent import load_agent

    ram = _fields(side, _position_keys(side))
    return Controller(load_agent(config), seed, side, ram)


def match_result(row: dict) -> dict:
    """The native local controller is Classic or the human. Our agent is external."""
    side = row["side"]
    if (
        not isinstance(side, int)
        or isinstance(side, bool)
        or side not in (1, 2)
        or row["opponent"] != "external"
    ):
        raise ValueError("Invalid NHL94 controller assignment")
    if not isinstance(row["completed"], bool):
        raise ValueError("Invalid NHL94 completion flag")
    index = 2 - side
    goals, shots = row["goals"], row["shots"]
    for counts in (goals, shots):
        if len(counts) != 2 or any(
            not isinstance(x, int) or isinstance(x, bool) or x < 0 for x in counts
        ):
            raise ValueError("Invalid NHL94 scoreboard")
    if row["goal_difference"] != goals[1 - index] - goals[index]:
        raise ValueError("NHL94 score and side disagree")
    return {
        **({"agent_decisions": row["agent_decisions"]} if row.get("agent_decisions") is not None else {}),
        "seed": row["seed"],
        "agent_side": "home" if index == 0 else "away",
        "completed": row["completed"],
        "frames": row["frames"],
        "score_for": goals[index],
        "score_against": goals[1 - index],
        "metrics": {"shots_for": shots[index], "shots_against": shots[1 - index]},
        "fingerprints": {
            key: row[key]
            for key in (
                "rom_sha256",
                "prepared_start_sha256",
                "actions_sha256",
                "external_actions_sha256",
            )
        },
    }


def benchmark_rows(report, seed, pairs, fixture, record_dir):
    expected = {(s, side) for s in range(seed, seed + pairs) for side in (1, 2)}
    matches = []
    for row in report["matches"]:
        key = (row["seed"], row["side"])
        if (
            row["local_controller"] != "classic"
            or row["fixture"] != fixture
            or row.get("classic_side", row["side"]) != row["side"]
            or key not in expected
        ):
            raise ValueError("Unexpected or duplicate NHL94 match")
        expected.remove(key)
        match = match_result(row)
        if record_dir is not None:
            path = (
                Path(record_dir).expanduser() / f"seed-{key[0]}-side-{key[1]}" / "inputs.jsonl.gz"
            )
            if path.is_file():
                match["replay"] = str(path)
        matches.append(match)
    missing = [
        {"seed": s, "agent_side": "away" if side == 1 else "home"} for s, side in sorted(expected)
    ]
    return matches, missing


def _native(options, record_dir):
    """Reuse the standalone evaluator, including its handling of interrupted matches."""
    if find_spec("stable_retro") is None:
        raise RuntimeError(INSTALL)
    if options["human"] and find_spec("pygame") is None:
        raise RuntimeError("Human play needs pygame-ce. Install the NHL94 display extra.")
    from nhl94_ai.evaluation import external

    if options["fixture"] not in external.FIXTURES:
        raise ValueError(f"Unknown NHL94 fixture {options['fixture']!r}")
    with TemporaryDirectory(prefix="nhl94-") as temp:
        output = Path(temp) / "native.json"
        # Preserve the SDK's four-frame default unless a ruleset sets the interval.
        args = external.build_parser().parse_args(["--adapter", options["adapter"], "--frame-skip", "4"])
        vars(args).update(options, output=str(output), record_dir=record_dir)
        try:
            return external.run(args)
        except RuntimeError:
            # The evaluator saves its partial report before raising for unfinished games.
            if not output.is_file():
                raise
            report = json.loads(output.read_text(encoding="utf-8"))
            if not any(not row["completed"] for row in report["matches"]):
                raise
            return report


def _online(request):
    from videogames_ai.peer import Peer

    peer = Peer()
    try:
        return _pair(request, peer)
    finally:
        peer.close()


def _pair(request, peer):
    from nhl94_ai.evaluation import external
    from nhl94_ai.evaluation.human_recording import HumanRecording

    role = request["role"]
    if role not in ("host", "guest"):
        raise ValueError("Expected host or guest")
    if request.get("watch") and find_spec("pygame") is None:
        raise RuntimeError("Watching needs the NHL94 display extra")
    fixture = request.get("fixture", DEFAULT_FIXTURE)
    seconds = request.get("seconds")
    seed = request["seed"]
    if fixture not in external.FIXTURES:
        raise ValueError("Invalid NHL94 fixture")
    if not isinstance(seed, int) or isinstance(seed, bool) or not 0 <= seed < 2**32:
        raise ValueError("Expected an unsigned 32-bit seed")
    if seconds is not None and (not isinstance(seconds, int) or isinstance(seconds, bool)
                                or not 1 <= seconds <= 300):
        raise ValueError("Expected 1 to 300 seconds")
    folder = Path(request["record_dir"]) if request.get("record_dir") else None
    if folder:
        folder.mkdir(parents=True, exist_ok=False)
    settings = {
        "ruleset": "standard-v1", "fixture": fixture, "seed": seed,
        "periods": 3 if seconds is None else 1, "seconds": seconds or 300,
        "agent_interval_frames": 4, "decision_hz": 15,
    }
    print(f"NHL94 standard-v1 (15 Hz)  {fixture}  seed {seed}  "
          f"{settings['periods']} × {settings['seconds']}s per leg", file=sys.stderr, flush=True)
    matches = []
    # The existing evaluator's 'side' identifies the slot opposite the adapter.
    for leg, side in enumerate((2, 1) if role == "host" else (1, 2), start=1):
        job = {**settings, "side": side, "leg": leg, "opponent": "external",
               "online": True, "human": False}
        recorder = HumanRecording(folder / f"leg-{leg}", job) if folder else None
        try:
            row = external.play_match({
                **job, "adapter": "nhl94_ai.integration:create", "adapter_config": request["agent"],
                "watch": request.get("watch", False), "pace": request.get("pace", True),
                "_recorder": recorder,
            }, peer=peer)
        except BaseException:
            if recorder:
                recorder.finish(error="Interrupted online leg")
            raise
        if recorder:
            recorder.finish(row)
        match = match_result(row)
        if recorder:
            match["replay"] = str(recorder.path / "inputs.jsonl.gz")
        matches.append(match)
        print(f"Leg {leg} ({match['agent_side']})  {match['score_for']}–{match['score_against']}",
              file=sys.stderr, flush=True)
    return {
        "settings": settings,
        "matches": matches,
        "versions": {"nhl94-ai": __version__, "stable-retro": version("stable-retro")},
    }


def run(request):
    """Translate a vgsai request into a native match and return agent-relative results."""
    if request.get("protocol") != 1 or request.get("game") != GAME:
        raise ValueError("Expected a protocol 1 NHL94 request")
    if request.get("operation") == "online":
        return _online(request)
    if request.get("operation") not in ("play", "benchmark"):
        raise ValueError("Unsupported NHL94 operation")
    human = request["operation"] == "play"
    side = request.get("human_side", "home") if human else "both"
    if human and side not in ("home", "away"):
        raise ValueError("human_side must be home or away")
    if request.get("opponent", OPPONENT) != OPPONENT:
        raise ValueError(f"Supported benchmark opponent: {OPPONENT}")
    fixture = request.get("fixture", DEFAULT_FIXTURE)
    seed = request["seed"]
    pairs = 1 if human else request["pairs"]
    seconds = request.get("seconds")
    record_dir = request.get("record_dir")
    options = {
        "agent": OPPONENT,
        "adapter": "nhl94_ai.integration:create",
        "adapter_config": request["agent"],
        "fixture": fixture,
        "seed": seed,
        "pairs": pairs,
        "periods": 3 if seconds is None else 1,
        "seconds": 300 if seconds is None else seconds,
        "side": side,
        "human": human,
    }
    ruleset = request.get("ruleset")
    if ruleset is not None:
        from nhl94_ai.evaluation.competition import RULESETS
        if ruleset not in RULESETS or human:
            raise ValueError("Unsupported benchmark ruleset")
        options.update(ruleset=ruleset, frame_skip=RULESETS[ruleset])
    report = _native(options, record_dir)
    if report.get("protocol") != "external-native-matches-v1":
        raise ValueError("Unsupported NHL94 match report protocol")
    for name, value in options.items():
        if report["settings"].get(name) != value:
            raise ValueError(f"NHL94 report disagrees with requested {name}")
    if human:
        (row,) = report["matches"]
        if (
            row["local_controller"] != "human"
            or row["side"] != (1 if side == "home" else 2)
            or row["fixture"] != fixture
            or row["seed"] != seed
        ):
            raise ValueError("Unexpected human controller assignment")
        return {"human_side": side, "user_quit": row["user_quit"], **match_result(row)}

    matches, missing = benchmark_rows(report, seed, pairs, fixture, record_dir)
    return {
        "settings": {
            "environment": ENVIRONMENT,
            "fixture": fixture,
            "opponent": OPPONENT,
            "mode": "regulation" if seconds is None else "single-period",
            "periods": options["periods"],
            "seconds_per_period": options["seconds"],
            "agent_interval_frames": RULESETS[ruleset] if ruleset else 1,
            **({"ruleset": ruleset, "decision_hz": 60 // RULESETS[ruleset]} if ruleset else {}),
            "classic_frame_skip": report["settings"]["frame_skip"],
        },
        "versions": {"nhl94-ai": __version__, "stable-retro": version("stable-retro")},
        "matches": matches,
        "missing": missing,
    }


def main():
    """Run in a dedicated interpreter with the bot project as its working directory."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    request = json.loads(args.request.read_text(encoding="utf-8"))
    output = args.output.resolve()
    response = {"protocol": 1, "game": GAME, "operation": request["operation"]}
    try:
        project = Path(request["project"]).resolve(strict=True)
        os.chdir(project)
        sys.path.insert(0, str(project))
        response["result"] = run(request)
    except (ValueError, RuntimeError, OSError, ImportError, TypeError, KeyError) as exc:
        response["error"] = f"{type(exc).__name__}: {exc}"
    output.write_text(json.dumps(response, allow_nan=False), encoding="utf-8")
    return 1 if "error" in response else 0


if __name__ == "__main__":
    sys.exit(main())
