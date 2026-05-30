#!/bin/bash
vllm serve Qwen/Qwen3.5-9B \
  --port 8000 \
  --dtype bfloat16 \
  --enable-auto-tool-choice \
  --tool-call-parser qwen3_coder \
  --max-model-len 8192
