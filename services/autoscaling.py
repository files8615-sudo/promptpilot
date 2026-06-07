from __future__ import annotations

from dataclasses import dataclass


@dataclass
class AutoScaleConfig:
    min_workers: int = 1
    max_workers: int = 12
    scale_step_up: int = 2
    scale_step_down: int = 2
    queue_wait_high_ms: int = 1500
    worker_p95_high_ms: int = 4000


def recommend_worker_count(current_workers: int, queue_depth: int, queue_wait_ms: float, worker_p95_ms: float, cfg: AutoScaleConfig) -> int:
    desired = current_workers

    if queue_depth <= 0:
        # Aggressive scale-down on idle to keep cost neutral.
        desired = max(cfg.min_workers, current_workers - cfg.scale_step_down)
        return desired

    if queue_wait_ms >= cfg.queue_wait_high_ms or worker_p95_ms >= cfg.worker_p95_high_ms:
        desired = min(cfg.max_workers, current_workers + cfg.scale_step_up)
    elif queue_depth < 5 and queue_wait_ms < (cfg.queue_wait_high_ms * 0.35):
        desired = max(cfg.min_workers, current_workers - 1)

    return desired
