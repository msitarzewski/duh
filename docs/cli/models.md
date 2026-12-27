# duh models

List configured providers and available models.

## Synopsis

```
duh models
```

## Description

Displays all models available through configured providers. Models are grouped by provider and show pricing and context window information.

This command is useful for verifying that your API keys are working and seeing which models duh will use for consensus.

## Options

No additional options. Uses `--config` from the global options.

## Examples

```bash
duh models
```

## Output format

```
anthropic:
  Claude Opus 5.6 (claude-opus-5-6)  ctx:1,000,000  in:$4.0/Mtok  out:$20.0/Mtok
  Claude Sonnet 5.6 (claude-sonnet-5-6)  ctx:1,000,000  in:$2.0/Mtok  out:$10.0/Mtok
  Claude Haiku 5.5 (claude-haiku-5-5)  ctx:1,000,000  in:$0.1/Mtok  out:$0.5/Mtok

openai:
  GPT-6.1 Terra (gpt-6.1-terra)  ctx:1,050,000  in:$1.0/Mtok  out:$5.0/Mtok
  GPT-6 Luna (gpt-6-luna)  ctx:1,050,000  in:$0.1/Mtok  out:$0.5/Mtok
  GPT-5.5 (gpt-5.5)  ctx:1,050,000  in:$5.0/Mtok  out:$30.0/Mtok
```

Each model shows:

- **Display name** -- Human-readable name
- **Model ID** -- API identifier in parentheses
- **Context window** -- Maximum tokens (input + output)
- **Input cost** -- USD per million input tokens
- **Output cost** -- USD per million output tokens

If no models are available, duh displays a message suggesting you check your API key configuration.

## Related commands

- [`ask`](ask.md) -- Use these models for a consensus query
- [`cost`](cost.md) -- See how much each model has cost
