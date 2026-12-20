# My NHL94 agent

Edit `MyAgent.act` in `agent.py`. The starter chases the puck, carries it toward the attacking net and tries to shoot. Keep your model and its dependencies in your private project. The linked game checkout provides `nhl94_ai.integration.Observation` and handles the native controller.

Run these commands from the generated project with the SDK installed and NHL94 linked.

```bash
vgsai describe nhl94
vgsai test
vgsai benchmark --seconds 30 --json
vgsai benchmark --pairs 1 --seed 42 --record-dir runs/first --output runs/first/report.json
vgsai play --human-side home
```

The tests use synthetic observations. Matches require the game's dependencies and your own compatible Genesis ROM. Human play requires display support. Choose `home` or `away`. Use the arrows to move, Z to clear or hold, X to pass or switch and C to shoot or check. Space pauses and Escape exits.

A regulation pair runs two games of three five-minute periods on the same seed, swapping sides. The 30-second command runs a single short period for each side. For a first experiment, change the shooting threshold in `agent.py` from 150 to 105. Rerun the tests and compare shots and goal difference by side over identical settings and seeds.

Use a new recording directory for every run. From the game environment, inspect the `replay` path in the report with `nhl94 replay-match runs/first/seed-42-side-1/inputs.jsonl.gz --watch`. The folder's side number is Classic's side, so the agent is away in this example. Omit `--watch` to verify a replay headlessly.
