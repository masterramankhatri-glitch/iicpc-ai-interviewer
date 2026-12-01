FROM python:3.11.18-slim-trixie@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34

# The program runs git in the candidate's repositories. curl and
# ca-certificates are needed once at build time to fetch the model.
RUN apt-get update && apt-get install -y --no-install-recommends git curl ca-certificates && rm -rf /var/lib/apt/lists/*

# Optional local model runtime (v2). Pinned exact version, installed from
# the publisher's prebuilt CPU wheel index (py3-none manylinux wheel), so
# no compiler is needed. If this install or the model below is missing at
# run time, copilot.py simply runs its deterministic core — the model is
# advisory only and never required.
RUN pip install --no-cache-dir --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu llama-cpp-python==0.3.38

WORKDIR /app
COPY copilot.py /app/copilot.py

# Qwen2.5-3B-Instruct, GGUF Q4_K_M, pinned by URL and verified by sha256
# (checksum computed from the file downloaded from this exact URL).
RUN curl -fL -o /app/model.gguf https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF/resolve/main/qwen2.5-3b-instruct-q4_k_m.gguf \
    && echo "626b4a6678b86442240e33df819e00132d3ba7dddfe1cdc4fbb18e0a9615c62d  /app/model.gguf" | sha256sum -c -

ENV COPILOT_MODEL_PATH=/app/model.gguf

ENTRYPOINT ["python", "/app/copilot.py"]
