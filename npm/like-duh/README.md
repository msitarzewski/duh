# like-duh

`like-duh` is an optional Node.js wrapper that forwards arguments to an installed Python `duh` CLI. It does not bundle or download the engine. If you do not need the Node.js wrapper, use `duh` directly.

## Install from source

You need Node.js 18+, Python 3.11+, and [uv](https://docs.astral.sh/uv/) for the commands below. The wrapper is in this repository; the public npm registry does not currently serve `like-duh`.

```bash
uv tool install git+https://github.com/msitarzewski/duh.git
git clone https://github.com/msitarzewski/duh.git
cd duh
npm install --global ./npm/like-duh
like-duh --version
```

If `duh` is not on your PATH, run `uv tool update-shell` and open a new terminal, or set `DUH_PATH` to the full path of the installed `duh` executable. Do not install `duh` from PyPI; that name belongs to an unrelated package.

After [configuring a model provider](https://github.com/msitarzewski/duh/blob/main/docs/getting-started/configuration.md), run:

```bash
like-duh ask "What database should I use?"
like-duh serve
```

## How it works

The wrapper checks `DUH_PATH` first, then looks for `duh` on PATH. It verifies the CLI version banner before forwarding arguments and returns the CLI's exit status. If neither lookup finds the engine, the wrapper prints the GitHub install command and exits with an error.
