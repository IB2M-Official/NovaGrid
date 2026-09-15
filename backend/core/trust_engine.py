"""
NovaGrid — Trust & Consensus Engine
===================================
Implements Byzantine Fault Detection via:
  • k=3 Redundant Task Consensus
  • Deterministic Honeypot generation & verification
  • Dynamic penalty scoring: Score_{n+1} = max(0, Score_n - 0.25)
  • Revocation threshold: Score < 0.50
"""

import hashlib
import json
import logging
from typing import Dict, Any, List, Optional
from redis.asyncio import Redis

logger = logging.getLogger("novagrid.trust_engine")

PENALTY_STEP = 0.25
REVOCATION_THRESHOLD = 0.50
DEFAULT_TRUST_SCORE = 1.00

REDIS_KEY_WORKER_PREFIX = "novagrid:worker:"
REDIS_KEY_HONEYPOT_SET = "novagrid:honeypots"

class TrustEngine:
    def __init__(self, redis: Redis):
        self.redis = redis

    async def get_worker_trust(self, worker_id: str) -> float:
        """Retrieves current trust score for a worker, defaulting to 1.0."""
        score = await self.redis.hget(f"{REDIS_KEY_WORKER_PREFIX}{worker_id}", "trust_score")
        if score is None:
            return DEFAULT_TRUST_SCORE
        return float(score.decode() if isinstance(score, bytes) else score)

    async def apply_penalty(self, worker_id: str) -> float:
        """
        Decrements worker score according to:
        Score_{n+1} = max(0, Score_n - 0.25)
        Revokes worker if Score < 0.50.
        """
        current = await self.get_worker_trust(worker_id)
        new_score = max(0.0, current - PENALTY_STEP)
        is_revoked = int(new_score < REVOCATION_THRESHOLD)
        
        await self.redis.hset(
            f"{REDIS_KEY_WORKER_PREFIX}{worker_id}",
            mapping={
                "trust_score": str(new_score),
                "is_revoked": str(is_revoked)
            }
        )
        logger.warning(
            "Worker %s penalized. Score: %.2f -> %.2f (Revoked: %s)",
            worker_id, current, new_score, bool(is_revoked)
        )
        return new_score

    async def verify_consensus(self, task_id: str, results: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        Consensus model for redundant tasks (k=3).
        Computes SHA-256 fingerprint of each canonical output JSON.
        """
        if len(results) != 3:
            raise ValueError("Consensus requires exactly k=3 results.")

        hashes = []
        for r in results:
            payload_str = json.dumps(r.get("result", {}), sort_keys=True)
            fingerprint = hashlib.sha256(payload_str.encode()).hexdigest()
            hashes.append((fingerprint, r["worker_id"], r))

        # Check for unanimous agreement: Hash(R1) == Hash(R2) == Hash(R3)
        if hashes[0][0] == hashes[1][0] == hashes[2][0]:
            return {
                "consensus": True,
                "status": "UNANIMOUS",
                "validated_result": hashes[0][2]["result"],
                "penalized_workers": []
            }

        # Check for majority agreement (2 vs 1)
        hash_counts = {}
        for h, w_id, _ in hashes:
            hash_counts[h] = hash_counts.get(h, []) + [w_id]

        majority_hash = None
        dissident_workers = []
        for h, workers in hash_counts.items():
            if len(workers) >= 2:
                majority_hash = h
            else:
                dissident_workers.extend(workers)

        if majority_hash:
            # Penalize the dissident worker
            for w_id in dissident_workers:
                await self.apply_penalty(w_id)

            chosen_result = next(r for h, _, r in hashes if h == majority_hash)
            return {
                "consensus": True,
                "status": "MAJORITY_RESOLVED",
                "validated_result": chosen_result["result"],
                "penalized_workers": dissident_workers
            }

        # Total split (all 3 differ) -> Penalize all and reject
        for _, w_id, _ in hashes:
            await self.apply_penalty(w_id)

        return {
            "consensus": False,
            "status": "TOTAL_DISSENSUS",
            "validated_result": None,
            "penalized_workers": [w_id for _, w_id, _ in hashes]
        }

    async def generate_honeypot(self) -> Dict[str, Any]:
        """Creates a deterministic mathematical honeypot to verify worker probing integrity."""
        seed = "novagrid_probe_seed_943"
        val = seed.encode()
        for _ in range(50000):
            val = hashlib.sha256(val).digest()
        expected_hex = val.hex()

        honeypot_task = {
            "task_type": "TYPE_MATH",
            "payload": {
                "algorithm": "SHA-256-ITERATIVE",
                "input_data": seed,
                "iterations": 50000
            },
            "is_honeypot": True,
            "expected_result": {"hash": expected_hex}
        }
        return honeypot_task
