"""Deep goalie alignment for manual takeover and pre-shot positioning."""
from dataclasses import replace

from nhl94_ai.agents.goalie import GoalieController, goalie_arrival
from nhl94_ai.game.motion import velocity


class DeepGoalie(GoalieController):
    """Use the same target to budget takeover time and steer the goalie."""

    def step(self, state, *, blocked=False):
        action = super().step(state, blocked=blocked)
        # The base lifecycle publishes its original plan after _position returns.
        if 'positioning_target' in self.diagnostics:
            self.diagnostics['target'] = self.diagnostics['positioning_target']
        return action

    @staticmethod
    def _deep_plan(state, plan):
        if plan.crossing_frames is None:
            sign = 1 if state.team1.net.y > 0 else -1
            vx, vy = velocity(state.puck)
            reference = plan.receiver or (state.puck.x+8*vx, state.puck.y+8*vy)
            distance = 260-reference[1]*sign
            if distance > 10:
                target = max(-28, min(28, reference[0]*10/distance)), sign*250
                return replace(plan, target=target)
        return plan

    def _takeover(self, state, plan, blocked, takeover_frames=None):
        plan = self._deep_plan(state, plan)
        self.diagnostics.update(takeover_target=plan.target,
                                reach_frames=goalie_arrival(state.team1.goalie, plan.target))
        return super()._takeover(state, plan, blocked, takeover_frames)

    def _position(self, state, plan):
        deep = self._deep_plan(state, plan)
        if deep is not plan:
            self.diagnostics.update(positioning_target=deep.target, destination=deep.target, waypoint=deep.target,
                                    reach_frames=goalie_arrival(state.team1.goalie, deep.target),
                                    reason='deeper pre-shot shooting line')
        return super()._position(state, deep)
