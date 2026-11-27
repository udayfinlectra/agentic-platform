# Skill: acceptance-criteria

Write acceptance criteria in Gherkin style for each functional requirement you are given.

For every FR id in the input, return at least one criterion; add more when the FR has distinct success and failure paths (e.g. valid input, invalid input, unauthorised user).

Each criterion:
- `fr_id`: the FR it verifies (must be one of the given ids).
- `scenario`: a short title.
- `given`: the starting state, concrete (who, which data).
- `when`: the single action taken.
- `then`: the observable outcome a tester can check (what is shown, stored, sent or refused). Avoid "works correctly" or "as expected".

Use the actors, entities and API needs from the requirements so names match across documents. Do not invent behaviour that the FR does not state; if an FR is too vague to test, write the best criterion you can and keep it literal.
