#!/usr/bin/env bash
# Download only the four files needed for offline tiny.en inference.
set -euo pipefail
destination=${1:?Pass a new directory for the test model}
revision=0d3d19a32d3338f10357c0889762bd8d64bbdeba
mkdir -- "$destination"
cd -- "$destination"
for file in config.json tokenizer.json vocabulary.txt model.bin; do
    curl -fsSL --proto '=https' --retry 3 --max-time 120 \
        "https://huggingface.co/Systran/faster-whisper-tiny.en/resolve/$revision/$file" \
        -o "$file"
done
sha256sum --check <<'HASHES'
14b1b421a90349bc551b881461426b561a874049cb9e4c4864f2ca384f6a7cc5  config.json
929c5252409436dce1b38a75d1abbcb5e132d170d8e324e4e04ed915fa2d22df  tokenizer.json
ff77588746d3a2595d32ab5b69ffd7b95ce2441ac57533cb66fc3eb575a115cf  vocabulary.txt
1a5afae06a4db91c975c9a9d78be5cc110ee4ea022ad57d55492e4550e936b2a  model.bin
HASHES
