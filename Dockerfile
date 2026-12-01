FROM python:3.11.18-slim-trixie@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34

# The program runs git in the candidate's repositories.
RUN apt-get update && apt-get install -y --no-install-recommends \
    git curl ca-certificates build-essential cmake && rm -rf /var/lib/apt/lists/*

RUN python -m pip install --no-cache-dir llama-cpp-python==0.3.16

RUN mkdir -p /app/models && \
    curl -fL --retry 4 \
    "https://huggingface.co/bartowski/Qwen2.5-3B-Instruct-GGUF/resolve/main/Qwen2.5-3B-Instruct-Q4_K_M.gguf" \
    -o /app/models/Qwen2.5-3B-Instruct-Q4_K_M.gguf

WORKDIR /app
COPY copilot.py /app/copilot.py

ENTRYPOINT ["python", "/app/copilot.py"]
