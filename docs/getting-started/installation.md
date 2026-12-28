# Installation

## Prerequisites

- **Python 3.11+**
- At least one API key: [Anthropic](https://console.anthropic.com/) or [OpenAI](https://platform.openai.com/)

## Install duh

Install from the GitHub repository. The PyPI package named `duh` is unrelated to this project.

=== "uv (recommended)"

    ```bash
    uv tool install git+https://github.com/msitarzewski/duh.git
    ```

    If `duh` is not on your PATH after installation, run `uv tool update-shell` and open a new terminal.

=== "pip"

    In an activated virtual environment:

    ```bash
    python -m pip install "git+https://github.com/msitarzewski/duh.git"
    ```

=== "Docker"

    No Python installation needed. See the [Docker guide](../guides/docker.md) for full setup.

    ```bash
    docker compose run duh ask "your question"
    ```

For use as a Python dependency, see [Library Usage](../python-api/library-usage.md).
For the optional Node.js wrapper, see [like-duh](https://github.com/msitarzewski/duh/tree/main/npm/like-duh).

## Set API keys

duh needs at least one provider API key. Set them as environment variables:

```bash
export ANTHROPIC_API_KEY=sk-ant-...
export OPENAI_API_KEY=sk-...
```

!!! tip "Add to your shell profile"
    Add the export lines to `~/.bashrc`, `~/.zshrc`, or equivalent so they persist across sessions.

Or keep them in `~/.config/duh/.env`, which duh reads no matter which folder you run it from:

```bash
ANTHROPIC_API_KEY=sk-ant-...
OPENAI_API_KEY=sk-...
```

Make the file readable only by you with `chmod 600 ~/.config/duh/.env`.

!!! warning "Both keys recommended"
    duh works best with multiple providers. Cross-model challenges (Claude vs GPT) produce stronger consensus than same-model self-critique.

## Verify installation

```bash
duh --version
duh models
```

The `models` command lists all available models grouped by provider. If you see models listed, you're ready to go.

!!! note "No models?"
    If `duh models` shows "No models available", check that your API keys are set correctly. See [Troubleshooting](../troubleshooting.md) for common issues.

## Next steps

- [Quickstart](quickstart.md) -- Run your first consensus query
- [Configuration](configuration.md) -- Customize duh's behavior
