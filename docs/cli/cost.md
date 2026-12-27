# duh cost

Show what your saved runs have cost.

## Synopsis

```
duh cost
```

## Description

Displays total spending across every saved run, including failed ones. Reads from the database, so it reflects all historical usage -- not just the current session.

Shows total cost, total tokens (input + output), and a per-model breakdown sorted by cost (highest first).

Only runs saved to the database are counted. `duh batch`, `duh ask --protocol auto` when it picks consensus, the MCP server, and REST requests that use the voting or decompose protocol don't save their runs, so their cost isn't included.

## Options

No additional options. Uses `--config` from the global options.

## Examples

```bash
duh cost
```

## Output format

```
Total cost: $1.2345
Total tokens: 45,230 input + 32,100 output

By model:
  anthropic:claude-opus-4-6: $0.8200 (15 calls)
  openai:gpt-5.2: $0.3145 (12 calls)
  openai:gpt-5-mini: $0.1000 (8 calls)
  Not broken down: $0.3000

Unconfirmed: up to $0.0500 more, from requests that ended without a usage report
Runs with no recorded cost: 4
```

- **Total cost** -- What all saved runs cost in USD
- **Total tokens** -- Aggregate input and output token counts
- **By model** -- Cost and number of saved replies per model, sorted by cost descending
- **Not broken down** -- The part of the total that can't be tied to one saved reply: overviews, follow-up suggestions, failed rounds, voting and decomposed runs, and runs saved before duh recorded a cost per reply
- **Unconfirmed** -- The most that failed or interrupted requests could add. The provider may have billed them, but never reported their usage. Not included in the total
- **Runs with no recorded cost** -- Saved runs that recorded no usage, such as older ones. What they cost is unknown, so the total leaves them out

The last three lines only appear when they apply. A fresh database shows `$0.0000` totals.

## Related commands

- [`models`](models.md) -- See per-model pricing
- [`ask`](ask.md) -- Run queries (which incur costs)
