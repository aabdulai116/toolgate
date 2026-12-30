package dev.toolgate.audit;

import java.sql.PreparedStatement;
import java.sql.SQLException;
import java.sql.Types;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;

import org.springframework.jdbc.core.BatchPreparedStatementSetter;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

/** The audit.audit_log table: saving events in batches, and searching them. */
@Repository
public class AuditStore {

	// ON CONFLICT DO NOTHING makes saving an event a second time harmless:
	// after a crash before XACK, or when the gateway also wrote it straight to
	// Postgres. The unique call_id is what makes this work.
	private static final String INSERT = """
			INSERT INTO audit_log (call_id, time, agent, method, tool, outcome, reason, duration_ms, input_bytes)
			VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
			ON CONFLICT (call_id) DO NOTHING
			""";

	private static final String COLUMNS = "id, call_id, time, agent, method, tool, outcome, reason, duration_ms, input_bytes, saved_at";

	private final JdbcTemplate jdbc;

	public AuditStore(JdbcTemplate jdbc) {
		this.jdbc = jdbc;
	}

	/** Saves every event in one batch. Returns how many rows were new. */
	public int saveAll(List<AuditEvent> events) {
		if (events.isEmpty()) {
			return 0;
		}
		int[] counts = jdbc.batchUpdate(INSERT, new BatchPreparedStatementSetter() {
			@Override
			public void setValues(PreparedStatement statement, int index) throws SQLException {
				AuditEvent event = events.get(index);
				statement.setObject(1, event.callId());
				statement.setObject(2, event.time());
				statement.setString(3, event.agent());
				statement.setString(4, event.method());
				statement.setString(5, event.tool());
				statement.setString(6, event.outcome());
				statement.setString(7, event.reason());
				statement.setDouble(8, event.durationMs());
				if (event.inputBytes() == null) {
					statement.setNull(9, Types.INTEGER);
				}
				else {
					statement.setInt(9, event.inputBytes());
				}
			}

			@Override
			public int getBatchSize() {
				return events.size();
			}
		});
		int added = 0;
		for (int count : counts) {
			// The Postgres driver reports 1 for a new row and 0 for one that
			// was already there. A driver that can't tell says
			// SUCCESS_NO_INFO (-2); we count those as new.
			if (count != 0) {
				added++;
			}
		}
		return added;
	}

	public record Row(
			long id,
			UUID callId,
			OffsetDateTime time,
			String agent,
			String method,
			String tool,
			String outcome,
			String reason,
			double durationMs,
			Integer inputBytes,
			OffsetDateTime savedAt) {
	}

	/** What to search for. Null means "any". */
	public record Search(
			String agent,
			String tool,
			String outcome,
			OffsetDateTime from,
			OffsetDateTime to,
			Cursor after,
			int limit) {
	}

	/** Where the last page ended: the (time, id) of its last row. */
	public record Cursor(OffsetDateTime time, long id) {
	}

	/** Newest first. Asks for one row more than the page, to know if there is a next page. */
	public List<Row> search(Search search) {
		StringBuilder sql = new StringBuilder("SELECT " + COLUMNS + " FROM audit_log WHERE true");
		List<Object> values = new ArrayList<>();
		if (search.agent() != null) {
			sql.append(" AND agent = ?");
			values.add(search.agent());
		}
		if (search.tool() != null) {
			sql.append(" AND tool = ?");
			values.add(search.tool());
		}
		if (search.outcome() != null) {
			sql.append(" AND outcome = ?");
			values.add(search.outcome());
		}
		if (search.from() != null) {
			sql.append(" AND time >= ?");
			values.add(search.from());
		}
		if (search.to() != null) {
			sql.append(" AND time < ?");
			values.add(search.to());
		}
		if (search.after() != null) {
			// Paging by the last row seen, not by OFFSET: rows saved while
			// someone pages can't shift a row onto two pages or skip one.
			sql.append(" AND (time, id) < (?, ?)");
			values.add(search.after().time());
			values.add(search.after().id());
		}
		sql.append(" ORDER BY time DESC, id DESC LIMIT ?");
		values.add(search.limit() + 1);
		return jdbc.query(sql.toString(), (result, rowNumber) -> new Row(
				result.getLong("id"),
				result.getObject("call_id", UUID.class),
				result.getObject("time", OffsetDateTime.class),
				result.getString("agent"),
				result.getString("method"),
				result.getString("tool"),
				result.getString("outcome"),
				result.getString("reason"),
				result.getDouble("duration_ms"),
				(Integer) result.getObject("input_bytes"),
				result.getObject("saved_at", OffsetDateTime.class)), values.toArray());
	}
}
