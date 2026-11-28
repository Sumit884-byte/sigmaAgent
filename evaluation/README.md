# Evaluation

These tools compare SigmaAgent with labels written by people. **No real-server results exist yet.**
`sample_extraction.jsonl` is 16 made-up messages for checking that the tool runs. Don't report scores
on it as evidence of quality.

## Extraction

1. Get the team's agreement. `--live` sends every labelled message to Gemini.
2. Pick messages at random, not only ones that look like updates. Aim for at least 200, and keep the ones with
   nothing to extract. They show how often the bot would interrupt people for no reason.
3. Have two people label them without seeing the model's output, then settle any differences.
4. Save one JSON object per line. `tasks` is the task list at the time, and `expected` is `[]` if there is no update:

   ```json
   {"id": "1", "author": "Alex", "message": "T1 is done", "tasks": [{"id": "T1", "title": "Auth", "status": "todo", "owners": []}], "expected": [{"action": "set_status", "task_id": "T1", "status": "done"}]}
   ```

5. Run the model once and save its output, then score the saved output as often as you like:

   ```bash
   python evaluation/evaluate.py extraction labels.jsonl --live --save predictions.jsonl
   python evaluation/evaluate.py extraction labels.jsonl --predictions predictions.jsonl
   ```

- **`llm_exact_match`**: a change counts only if every field matches. Titles of new tasks must match too, apart from case.
- **`llm_false_alarm_rate`**: the share of messages with no update where the model suggested one.
- **`blocker_detection`**: compares the model with the regex rules. The rules don't produce task changes, so this only
  checks whether each one noticed a blocker.

A `null` score means there was nothing to measure. Run `extraction` without `--live` or `--predictions` to score only the rules.
If you change the prompt after seeing the results, use new messages for the final score.

## Expertise

Ask teammates, separately and without showing them SigmaAgent's ranking, who they would ask about each topic. Use names
exactly as they appear in the graph. Mark each topic `tune` or `test` before looking at any results:

```json
{"topic": "billing", "experts": ["Priya"], "split": "test"}
```

```bash
python evaluation/evaluate.py expertise experts.jsonl --guild YOUR_SERVER_ID
```

This only reads from the graph. It reports how often a named expert is first or in the top three, next to a baseline that
always picks the people with the most commits. Adjust weights using only `tune` topics, and report only `test` results.

Real messages and labels are private. Files in `evaluation/private/` are ignored by Git and left out of Docker images.
