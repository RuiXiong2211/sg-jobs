#!/bin/zsh
cd "${0:A:h}" && exec uv run --no-dev server.py
