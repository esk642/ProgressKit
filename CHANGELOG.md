# Changes

## 1.0.0

- First public release. The display behaviour is the same as 0.1.0.

## 0.1.0

- Show the speed of a restored or later-phase bar from the work done since it began.
- Treat a 0x0 terminal size as unknown instead of hiding all but one row.
- Add BarRow, a tqdm-shaped bar with English or Korean time labels.
- Add opt-in compact message prefixes and unwrapped log lines; preserve prior defaults.
- Preserve failures raised after loop exhaustion inside a track context.
- Show all status rows on short terminals and exit quietly when CLI stdout closes.
- Batch durable pipeline-example writes instead of syncing every input line.
- Explicit Progress/Task API and iterator convenience function.
- Single-line, fixed multiline, plain and file output.
- Shared independent producers and parent/worker reporting.
- Checkpoint-supplied resume, distinct task/run outcomes, scoped styling.
- Local source/wheel installation and watch/status CLI.
