"""意图/分发运行时指标：线程安全聚合，供 /api/agent/metrics 观测。"""

from __future__ import annotations

import threading
from collections import deque


class Metrics:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.intent_counts: dict[str, int] = {}
        self.source_counts: dict[str, int] = {}
        self.conf_sum = 0.0
        self.total = 0
        self.degraded = 0
        self.failed = 0
        self.latencies: deque[float] = deque(maxlen=512)

    def record(self, intent: str, confidence: float, source: str, degraded: bool, ok: bool, latency_ms: int) -> None:
        with self._lock:
            self.intent_counts[intent] = self.intent_counts.get(intent, 0) + 1
            self.source_counts[source] = self.source_counts.get(source, 0) + 1
            self.conf_sum += max(0.0, min(1.0, float(confidence)))
            self.total += 1
            self.degraded += 1 if degraded else 0
            self.failed += 0 if ok else 1
            self.latencies.append(float(latency_ms))

    def snapshot(self) -> dict:
        with self._lock:
            total = self.total
            latencies = list(self.latencies)
            return {
                "total": total,
                "intent_distribution": dict(self.intent_counts),
                "source_distribution": dict(self.source_counts),
                "avg_confidence": round(self.conf_sum / total, 4) if total else 0.0,
                "degraded_rate": round(self.degraded / total, 4) if total else 0.0,
                "failure_rate": round(self.failed / total, 4) if total else 0.0,
                "avg_latency_ms": round(sum(latencies) / len(latencies), 2) if latencies else 0.0,
                "p95_latency_ms": round(sorted(latencies)[int(len(latencies) * 0.95) - 1], 2)
                if latencies
                else 0.0,
            }


metrics = Metrics()