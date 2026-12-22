# Local agent development

- Read `vgsai.toml` and `vgsai describe nhl94 --json`. Work on the agent in this project.
- Return the full set of held buttons each decision. Under standard-v1 the runner holds the buttons for four native frames. Use an empty list to release them. Handle intermissions and frames with no selected player.
- Use `vgsai test` after editing. It needs no ROM.
- For comparisons, use the same fixture, seeds, pairs and duration before and after. Check the JSON completion status. A short smoke test alone says little about strength.
- Keep private models, ROMs and recordings local. Run only trusted code.
