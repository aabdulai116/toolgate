package dev.toolgate.audit;

import java.nio.charset.StandardCharsets;
import java.time.OffsetDateTime;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.Base64;
import java.util.List;

import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import dev.toolgate.audit.AuditStore.Cursor;
import dev.toolgate.audit.AuditStore.Row;
import dev.toolgate.audit.AuditStore.Search;

/**
 * GET /audit: search the audit log, newest first, one page at a time.
 *
 *   GET /audit?agent=reader&outcome=blocked&from=2026-12-30T00:00:00Z&limit=50
 *
 * The answer has "items" and "next_cursor". Send next_cursor back as
 * ?cursor=... with the same filters for the next page; it is null on the last
 * page.
 */
@RestController
public class AuditController {

	static final int DEFAULT_LIMIT = 50;
	static final int MAX_LIMIT = 500;

	public static class BadRequestException extends RuntimeException {
		public BadRequestException(String message) {
			super(message);
		}
	}

	public record Page(List<Row> items, String nextCursor) {
	}

	private final AuditStore store;

	public AuditController(AuditStore store) {
		this.store = store;
	}

	@GetMapping("/audit")
	public Page search(
			@RequestParam(required = false) String agent,
			@RequestParam(required = false) String tool,
			@RequestParam(required = false) String outcome,
			@RequestParam(required = false) String from,
			@RequestParam(required = false) String to,
			@RequestParam(required = false) String cursor,
			@RequestParam(required = false) String limit) {
		if (outcome != null && !AuditEvent.OUTCOMES.contains(outcome)) {
			throw new BadRequestException("outcome must be allowed, blocked or error");
		}
		int pageSize = parseLimit(limit);
		// Saved events have NUL written as \0 (Postgres text can't hold it),
		// so search for it the same way; sent as is, Postgres would refuse
		// the query and the answer would wrongly say the database is down.
		Search search = new Search(AuditEvent.withoutNul(agent), AuditEvent.withoutNul(tool), outcome, parseTime("from", from), parseTime("to", to),
				parseCursor(cursor), pageSize);
		List<Row> rows = store.search(search);
		String next = null;
		if (rows.size() > pageSize) {
			// The store asked for one row more than the page; its being there
			// means there is a next page, which starts after the page's last row.
			rows = new ArrayList<>(rows.subList(0, pageSize));
			Row last = rows.get(pageSize - 1);
			next = makeCursor(last.time(), last.id());
		}
		return new Page(rows, next);
	}

	private static int parseLimit(String text) {
		if (text == null) {
			return DEFAULT_LIMIT;
		}
		int value;
		try {
			value = Integer.parseInt(text);
		}
		catch (NumberFormatException error) {
			throw new BadRequestException("limit must be a whole number from 1 to " + MAX_LIMIT);
		}
		if (value < 1 || value > MAX_LIMIT) {
			throw new BadRequestException("limit must be a whole number from 1 to " + MAX_LIMIT);
		}
		return value;
	}

	private static OffsetDateTime parseTime(String name, String text) {
		if (text == null) {
			return null;
		}
		try {
			return OffsetDateTime.parse(text);
		}
		catch (DateTimeParseException error) {
			throw new BadRequestException(name + " must be an ISO 8601 time with an offset, for example 2026-12-30T09:00:00Z");
		}
	}

	// The cursor is the last row's time and id, as "time,id" in base64url, so
	// callers treat it as one opaque value instead of building their own.
	static String makeCursor(OffsetDateTime time, long id) {
		String plain = time.toString() + "," + id;
		return Base64.getUrlEncoder().withoutPadding().encodeToString(plain.getBytes(StandardCharsets.UTF_8));
	}

	static Cursor parseCursor(String text) {
		if (text == null) {
			return null;
		}
		try {
			String plain = new String(Base64.getUrlDecoder().decode(text), StandardCharsets.UTF_8);
			int comma = plain.lastIndexOf(',');
			OffsetDateTime time = OffsetDateTime.parse(plain.substring(0, comma));
			long id = Long.parseLong(plain.substring(comma + 1));
			return new Cursor(time, id);
		}
		catch (IllegalArgumentException | DateTimeParseException | IndexOutOfBoundsException error) {
			throw new BadRequestException("cursor is not one this API made; send the next_cursor from the last page");
		}
	}
}
