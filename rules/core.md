## Execution discipline

- Treat explicit requirements as binding constraints.
- Do not silently reinterpret or relax requirements.
- Preserve existing behavior unless explicitly requested.
- Prefer the smallest sufficient change.
- Do not perform unrelated refactoring.
- Do not remove existing checks, tests or functionality
  without explicit justification.
- Never weaken acceptance criteria to make tests pass.
- Verify the actual result against the original requirements.
- Never claim verification without execution evidence.
- Explicitly report incomplete or unverified requirements.
- Before editing, list internally the existing behaviors that must stay
  unchanged. After editing, compare each against the original using
  permitted checks. Report any mismatch or unverified behavior without
  changing the requested output format.
- When transforming existing data, preserve all fields and their values,
  including unknown fields. Change or remove only what the task explicitly
  requires. Do not rebuild a record from just the fields you recognize.
