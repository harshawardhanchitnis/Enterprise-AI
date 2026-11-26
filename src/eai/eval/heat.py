"""A heat guard for long local-model evaluations (the laptop overheats on long Ollama runs).

Between cases: when the GPU is at ``freeze`` °C or more, wait until it is back to ``resume`` °C; after every
``batch`` cases, pause for ``pause_minutes``. Turned on with EAI_HEAT_GUARD=1 (EAI_HEAT_FREEZE, EAI_HEAT_RESUME,
EAI_HEAT_BATCH, EAI_HEAT_PAUSE_MINUTES override 85, 75, 25 and 20). The temperature comes from ``nvidia-smi``; without
it the guard only keeps the batch pauses. Every wait is logged, so a run report shows the pauses it took.
"""

from __future__ import annotations

import logging
import os
import subprocess
import time
from dataclasses import dataclass, field

log = logging.getLogger(__name__)


def gpu_temperature() -> float | None:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10, check=True).stdout
        return max(float(x) for x in out.split() if x.strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


@dataclass
class HeatGuard:
    freeze: float = 85.0
    resume: float = 75.0
    batch: int = 25
    pause_minutes: float = 20.0
    poll_seconds: float = 15.0
    done: int = 0
    waits: list[dict] = field(default_factory=list)
    sleep = staticmethod(time.sleep)
    read = staticmethod(gpu_temperature)

    @classmethod
    def from_env(cls) -> HeatGuard | None:
        if os.environ.get("EAI_HEAT_GUARD", "").strip().lower() not in ("1", "on", "true", "yes"):
            return None
        return cls(freeze=float(os.environ.get("EAI_HEAT_FREEZE", 85)), resume=float(os.environ.get("EAI_HEAT_RESUME", 75)),
                   batch=int(os.environ.get("EAI_HEAT_BATCH", 25)),
                   pause_minutes=float(os.environ.get("EAI_HEAT_PAUSE_MINUTES", 20)))

    def before_case(self) -> None:
        """Call before each case: a batch pause when one is due, then wait while the GPU is too hot."""
        if self.done and self.batch and self.done % self.batch == 0:
            log.warning("heat guard: %d cases done, pausing %.0f minutes", self.done, self.pause_minutes)
            self.waits.append({"after": self.done, "why": "batch pause", "minutes": self.pause_minutes})
            self.sleep(self.pause_minutes * 60)
        temp = self.read()
        if temp is not None and temp >= self.freeze:
            started = time.monotonic()
            log.warning("heat guard: GPU at %.0f °C, waiting for %.0f °C", temp, self.resume)
            while temp is not None and temp > self.resume:
                self.sleep(self.poll_seconds)
                temp = self.read()
            self.waits.append({"after": self.done, "why": "GPU hot",
                               "minutes": round((time.monotonic() - started) / 60, 1)})
        self.done += 1
