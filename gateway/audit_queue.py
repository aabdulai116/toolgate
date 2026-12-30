"""Puts each audit entry on the Redis stream "audit", for audit-service to save.

The call doesn't wait for Postgres any more, only for one XADD to Redis, which
the gateway already talks to for every rate limit check. audit-service reads
the stream, saves the entries in batches, and only then removes them.

If Redis can't take an entry, it is written straight to Postgres instead, so
nothing is lost while Redis is down. Both paths carry the same call_id, and
the table keeps call_id unique, so an entry that reached both is still one row.
"""

import logging

import redis.asyncio
from audit_log import AuditEntry, AuditLog, without_nul
from metrics import GatewayMetrics
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)

STREAM = "audit"


def stream_fields(entry: AuditEntry) -> dict[str, str]:
    """The event as Redis stores it: every value a string. A missing value
    (no agent for a request with a bad key, for example) is left out, and
    audit-service reads a missing field as NULL."""
    fields = {
        "call_id": entry.call_id,
        # ISO 8601 with microseconds and +00:00, which Java's
        # OffsetDateTime.parse reads as is.
        "time": entry.time.isoformat(),
        "method": without_nul(entry.method),
        "outcome": entry.outcome,
        "duration_ms": str(round(entry.duration_ms, 2)),
    }
    agent = without_nul(entry.agent)
    if agent is not None:
        fields["agent"] = agent
    tool = without_nul(entry.tool)
    if tool is not None:
        fields["tool"] = tool
    reason = without_nul(entry.reason)
    if reason is not None:
        fields["reason"] = reason
    if entry.input_bytes is not None:
        fields["input_bytes"] = str(entry.input_bytes)
    return fields


class AuditQueue:
    def __init__(self, client: redis.asyncio.Redis, fallback: AuditLog, metrics: GatewayMetrics):
        self.client = client
        self.fallback = fallback
        self.metrics = metrics

    async def write(self, entry: AuditEntry) -> None:
        try:
            # No MAXLEN: trimming could drop entries nobody has saved yet.
            # audit-service deletes each entry once it is in Postgres.
            await self.client.xadd(STREAM, stream_fields(entry))
            self.metrics.record_audit_write("queue")
            return
        except (RedisError, OSError, TimeoutError) as error:
            logger.warning(
                "could not put audit entry %s on the Redis stream, writing it to Postgres: %s", entry.call_id, error
            )
        try:
            await self.fallback.write(entry)
            self.metrics.record_audit_write("database")
        except Exception:
            self.metrics.record_audit_write("lost")
            # The call has already happened, so failing it now would not undo
            # it. Log loudly instead, with the whole entry; see design.md.
            logger.exception("could not write audit row to Redis or Postgres: %r", entry)
