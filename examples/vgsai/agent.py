"""A small starting policy. Replace act() with your own strategy or model."""

from videogames_ai import Agent
from nhl94_ai.integration import Observation


class MyAgent(Agent[Observation]):
    def reset(self):
        self.next_shot = 0

    def act(self, observation: Observation) -> list[str]:
        player = observation.player
        if observation.phase != "play" or player is None:
            return []

        buttons = []
        dx = observation.puck.x - player.x
        dy = observation.puck.y - player.y
        if observation.has_puck:
            # Carry toward the attacking end, then tap shoot near the net.
            dx = -player.x
            dy = 1 if observation.attacking_up else -1
            buttons.append("UP" if dy > 0 else "DOWN")
            if player.y * dy > 150 and observation.frame >= self.next_shot:
                self.next_shot = observation.frame + 20
                buttons.append("C")
        elif abs(dy) > 4:
            buttons.append("UP" if dy > 0 else "DOWN")

        if abs(dx) > 4:
            buttons.append("RIGHT" if dx > 0 else "LEFT")
        return buttons
