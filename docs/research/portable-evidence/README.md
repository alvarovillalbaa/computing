# Which inputs can another field reconstruct?

## Questions and order

1. Can another field identify the producer revision and every input required for replay?
2. Which inputs remain unavailable under the producer’s access and reuse rules?
3. Does reconstruction reject a changed pin or missing file before executing the study?

## Hypotheses

Explicit ownership and matching input digests may be sufficient for repeatable staging when all declared artifacts are available. An undeclared file dependency or an accepted wrong pin would falsify that claim for the selected pair.

## Reasoning

The [original transfer](../../findings.md) retained its wrong-pin controls. File identity can be checked separately from permission to redistribute inputs or the scientific validity of a replay.

## Method

Use a second approved producer pair. Compare the [manifest](../../../research-workspace.json) with each producer’s instructions and declared data rights. Check the original digests in isolation. Keep missing inputs and wrong-pin controls separate from the positive case. Stop before replay if evidence or access is missing.

## Evidence and status

The [existing report](../../findings.md) describes one archived transfer and two rejected controls. Extending it to a second pair is a proposal. No new replay is reported here.

[Sources](../../../SOURCES.md) · [Open checks](../../../GAPS.md)
