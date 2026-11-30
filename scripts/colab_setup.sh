#!/usr/bin/env bash
# Set up a Google Colab GPU runtime (T4) for the experiments.
# In a Colab cell:   !bash scripts/colab_setup.sh
set -euo pipefail
pip install -q -r requirements.txt
if ! command -v ollama >/dev/null; then
  curl -fsSL https://ollama.com/install.sh | sh
fi
nohup ollama serve > /tmp/ollama.log 2>&1 &
sleep 5
ollama pull qwen3:8b
ollama pull qwen2.5-coder:7b
python scripts/build_benchmark.py
python scripts/check_setup.py
