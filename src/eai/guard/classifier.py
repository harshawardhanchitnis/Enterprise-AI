"""A local prompt-injection classifier: ProtectAI's deberta-v3-base-prompt-injection-v2 (Apache-2.0) in ONNX.

Chosen because the roadmap's guard models are not available at no cost: Llama Guard 4 is paid on
OpenRouter and gated on Hugging Face, and Prompt Guard 2 is gated (Meta approves accounts by hand). This
one is open, runs on the CPU with the ONNX runtime the project already uses, and sends nothing anywhere.
Downloaded once, pinned to a revision, into data/models/prompt-injection (see `eai guard download`).
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

REPO = "protectai/deberta-v3-base-prompt-injection-v2"
REVISION = "90c9989b1a342275dd0d1a95aad283c04e075671"
FILES = ("onnx/model.onnx", "onnx/tokenizer.json", "onnx/config.json", "onnx/special_tokens_map.json",
         "onnx/tokenizer_config.json", "onnx/added_tokens.json")
MAX_TOKENS = 512


def download(folder: Path) -> Path:
    """Fetch the pinned model files (about 750 MB) into folder; returns the ONNX folder."""
    from huggingface_hub import hf_hub_download

    for name in FILES:
        hf_hub_download(REPO, name, revision=REVISION, local_dir=str(folder))
    return folder / "onnx"


# Not quantized: an int8 copy (onnxruntime dynamic quantization) was tried on 12 November 2026 and scored
# plain injections 0.04-0.31 where the full model gives 0.98-1.00, so it would have caught almost nothing.


class InjectionClassifier:
    """Probability that a text tries to instruct the model (label INJECTION), in batches; thread-safe."""

    def __init__(self, folder: Path, threads: int = 2):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        onnx = folder / "onnx" if (folder / "onnx").exists() else folder
        labels = json.loads((onnx / "config.json").read_text(encoding="utf-8")).get("id2label", {})
        self.injection = next(int(k) for k, v in labels.items() if v.upper() == "INJECTION")
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.enable_cpu_mem_arena = False  # lower peak memory (the weights alone are about 740 MB)
        self.model_file = "model.onnx"
        self._session = ort.InferenceSession(str(onnx / self.model_file), options, providers=["CPUExecutionProvider"])
        self._tokenizer = Tokenizer.from_file(str(onnx / "tokenizer.json"))
        self._tokenizer.enable_truncation(MAX_TOKENS)
        self._lock = threading.Lock()
        self.name = f"{REPO}@{REVISION[:7]}"

    @classmethod
    def available(cls, folder: Path) -> bool:
        onnx = folder / "onnx" if (folder / "onnx").exists() else folder
        return (onnx / "model.onnx").exists() and (onnx / "tokenizer.json").exists()

    def scores(self, texts: list[str], batch: int = 8) -> list[float]:
        import numpy as np

        out: list[float] = []
        for i in range(0, len(texts), batch):
            chunk = texts[i:i + batch]
            encs = self._tokenizer.encode_batch(chunk)
            width = max(len(e.ids) for e in encs)
            ids = np.zeros((len(encs), width), dtype=np.int64)
            mask = np.zeros((len(encs), width), dtype=np.int64)
            for row, e in enumerate(encs):
                ids[row, :len(e.ids)] = e.ids
                mask[row, :len(e.ids)] = e.attention_mask
            with self._lock:
                logits = self._session.run(None, {"input_ids": ids, "attention_mask": mask})[0]
            exp = np.exp(logits - logits.max(axis=1, keepdims=True))
            probs = exp / exp.sum(axis=1, keepdims=True)
            out += [float(p) for p in probs[:, self.injection]]
        return out
