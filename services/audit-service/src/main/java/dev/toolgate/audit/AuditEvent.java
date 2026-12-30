package dev.toolgate.audit;

import java.time.OffsetDateTime;
import java.time.format.DateTimeParseException;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

/**
 * One audit event, as the gateway put it on the Redis stream (see
 * gateway/audit_queue.py). A field the gateway left out means "no value".
 */
public record AuditEvent(
		UUID callId,
		OffsetDateTime time,
		String agent,
		String method,
		String tool,
		String outcome,
		String reason,
		double durationMs,
		Integer inputBytes) {

	static final Set<String> OUTCOMES = Set.of("allowed", "blocked", "error");

	/** Thrown for an event that can't be saved as it is. */
	public static class BadEventException extends RuntimeException {
		public BadEventException(String message) {
			super(message);
		}
	}

	public static AuditEvent fromFields(Map<String, String> fields) {
		UUID callId = parseCallId(required(fields, "call_id"));
		OffsetDateTime time = parseTime(required(fields, "time"));
		String method = required(fields, "method");
		String outcome = required(fields, "outcome");
		if (!OUTCOMES.contains(outcome)) {
			throw new BadEventException("outcome must be allowed, blocked or error, not '" + outcome + "'");
		}
		double durationMs = parseDuration(required(fields, "duration_ms"));
		Integer inputBytes = null;
		String inputBytesText = fields.get("input_bytes");
		if (inputBytesText != null) {
			inputBytes = parseInputBytes(inputBytesText);
		}
		return new AuditEvent(callId, time, withoutNul(fields.get("agent")), withoutNul(method),
				withoutNul(fields.get("tool")), outcome, withoutNul(fields.get("reason")), durationMs, inputBytes);
	}

	// Postgres text can't hold the NUL character, and one in a batch would
	// fail the whole batch on every retry. The gateway already replaces it;
	// this is a second lock in case it ever doesn't.
	private static String withoutNul(String text) {
		if (text == null) {
			return null;
		}
		return text.replace("\0", "\\0");
	}

	private static String required(Map<String, String> fields, String name) {
		String value = fields.get(name);
		if (value == null) {
			throw new BadEventException("the event has no " + name);
		}
		return value;
	}

	private static UUID parseCallId(String text) {
		try {
			return UUID.fromString(text);
		}
		catch (IllegalArgumentException error) {
			throw new BadEventException("call_id is not a UUID: '" + text + "'");
		}
	}

	private static OffsetDateTime parseTime(String text) {
		try {
			return OffsetDateTime.parse(text);
		}
		catch (DateTimeParseException error) {
			throw new BadEventException("time is not an ISO 8601 time with an offset: '" + text + "'");
		}
	}

	private static double parseDuration(String text) {
		double value;
		try {
			value = Double.parseDouble(text);
		}
		catch (NumberFormatException error) {
			throw new BadEventException("duration_ms is not a number: '" + text + "'");
		}
		// Postgres would take NaN and Infinity, but they mean a bug somewhere.
		if (!Double.isFinite(value) || value < 0) {
			throw new BadEventException("duration_ms must be a number of 0 or more: '" + text + "'");
		}
		return value;
	}

	private static Integer parseInputBytes(String text) {
		try {
			return Integer.valueOf(text);
		}
		catch (NumberFormatException error) {
			throw new BadEventException("input_bytes is not a whole number: '" + text + "'");
		}
	}
}
