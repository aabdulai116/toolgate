package dev.toolgate.audit;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import io.micrometer.core.instrument.MeterRegistry;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.annotation.Import;
import org.springframework.data.redis.connection.stream.Consumer;
import org.springframework.data.redis.connection.stream.MapRecord;
import org.springframework.data.redis.connection.stream.ReadOffset;
import org.springframework.data.redis.connection.stream.StreamOffset;
import org.springframework.data.redis.connection.stream.StreamReadOptions;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.jdbc.core.JdbcTemplate;

/** The stream reader, against a real Redis and Postgres, one round at a time. */
@SpringBootTest(properties = {
		"toolgate.audit-token=" + AuditStreamTest.TOKEN,
		"toolgate.audit.start-reading=false",
		"toolgate.audit.consumer-name=test-copy",
		"toolgate.audit.claim-idle=1s",
		"toolgate.audit.claim-every=0s" })
@Import(TestServices.class)
class AuditStreamTest {

	static final String TOKEN = "test-audit-token-0123456789abcdef0123456789";

	@Autowired
	private AuditStream stream;

	@Autowired
	private AuditStore store;

	@Autowired
	private StringRedisTemplate redis;

	@Autowired
	private JdbcTemplate jdbc;

	@Autowired
	private MeterRegistry meters;

	@BeforeEach
	void startEmpty() {
		redis.delete(List.of(AuditStream.STREAM, AuditStream.DEAD_STREAM));
		jdbc.execute("TRUNCATE audit.audit_log RESTART IDENTITY");
		// Deleting the stream also deleted the group, which the shared
		// reader made in an earlier test. Make it again, as the reader would.
		redis.opsForStream().add(AuditStream.STREAM, Map.of("setup", "x"));
		redis.opsForStream().createGroup(AuditStream.STREAM, ReadOffset.latest(), AuditStream.GROUP);
		redis.opsForStream().trim(AuditStream.STREAM, 0);
	}

	/** An event in exactly the shape gateway/audit_queue.py writes. */
	static Map<String, String> gatewayEvent(String callId, String agent, String tool, String outcome) {
		Map<String, String> fields = new HashMap<>();
		fields.put("call_id", callId);
		fields.put("time", "2026-12-30T01:02:03.456789+00:00");
		fields.put("agent", agent);
		fields.put("method", "tools/call");
		fields.put("tool", tool);
		fields.put("outcome", outcome);
		fields.put("duration_ms", "1.23");
		fields.put("input_bytes", "17");
		return fields;
	}

	private void add(Map<String, String> fields) {
		redis.opsForStream().add(AuditStream.STREAM, fields);
	}

	private int rows() {
		return jdbc.queryForObject("SELECT count(*) FROM audit.audit_log", Integer.class);
	}

	private long streamLength(String key) {
		Long size = redis.opsForStream().size(key);
		if (size == null) {
			return 0;
		}
		return size;
	}

	private long pending() {
		return redis.opsForStream().pending(AuditStream.STREAM, AuditStream.GROUP).getTotalPendingMessages();
	}

	private double counter(String name) {
		return meters.get(name).counter().count();
	}

	@Test
	void anEventIsSavedOnceAndThenRemovedFromTheStream() {
		String callId = UUID.randomUUID().toString();
		add(gatewayEvent(callId, "reader", "notes_search", "allowed"));

		assertThat(stream.runOnce()).isEqualTo(1);

		Map<String, Object> row = jdbc.queryForMap("SELECT * FROM audit.audit_log");
		assertThat(row.get("call_id")).hasToString(callId);
		assertThat(row.get("agent")).isEqualTo("reader");
		assertThat(row.get("tool")).isEqualTo("notes_search");
		assertThat(row.get("outcome")).isEqualTo("allowed");
		assertThat(row.get("duration_ms")).isEqualTo(1.23);
		assertThat(row.get("input_bytes")).isEqualTo(17);
		// The call's own time, not the time the row was saved.
		assertThat(jdbc.queryForObject("SELECT time = '2026-12-30T01:02:03.456789Z'::timestamptz FROM audit.audit_log",
				Boolean.class)).isTrue();
		assertThat(streamLength(AuditStream.STREAM)).isZero();
		assertThat(pending()).isZero();

		// Nothing left to read.
		assertThat(stream.runOnce()).isZero();
		assertThat(rows()).isEqualTo(1);
	}

	@Test
	void missingFieldsAreSavedAsNull() {
		// A refused request with a bad key: no agent, no tool, no size.
		Map<String, String> fields = gatewayEvent(UUID.randomUUID().toString(), "x", "x", "blocked");
		fields.remove("agent");
		fields.remove("tool");
		fields.remove("input_bytes");
		fields.put("reason", "wrong key");
		add(fields);

		stream.runOnce();

		Map<String, Object> row = jdbc.queryForMap("SELECT agent, tool, input_bytes, reason FROM audit.audit_log");
		assertThat(row.get("agent")).isNull();
		assertThat(row.get("tool")).isNull();
		assertThat(row.get("input_bytes")).isNull();
		assertThat(row.get("reason")).isEqualTo("wrong key");
	}

	@Test
	void aBatchIsSavedTogether() {
		for (int i = 0; i < 250; i++) {
			add(gatewayEvent(UUID.randomUUID().toString(), "reader", "notes_search", "allowed"));
		}
		// The batch size is 100.
		assertThat(stream.runOnce()).isEqualTo(100);
		assertThat(stream.runOnce()).isEqualTo(100);
		assertThat(stream.runOnce()).isEqualTo(50);
		assertThat(rows()).isEqualTo(250);
		assertThat(streamLength(AuditStream.STREAM)).isZero();
	}

	@Test
	void theSameEventTwiceIsStillOneRow() {
		String callId = UUID.randomUUID().toString();
		add(gatewayEvent(callId, "reader", "notes_search", "allowed"));
		add(gatewayEvent(callId, "reader", "notes_search", "allowed"));
		double repeatedBefore = counter("toolgate_audit_repeated");

		stream.runOnce();

		assertThat(rows()).isEqualTo(1);
		assertThat(counter("toolgate_audit_repeated") - repeatedBefore).isEqualTo(1);
		assertThat(streamLength(AuditStream.STREAM)).isZero();
	}

	@Test
	void anEventTheGatewayAlsoWroteToPostgresIsStillOneRow() {
		// Redis timed out on the gateway, so it wrote the row itself, but the
		// XADD had in fact reached Redis.
		String callId = UUID.randomUUID().toString();
		Map<String, String> fields = gatewayEvent(callId, "reader", "notes_search", "allowed");
		store.saveAll(List.of(AuditEvent.fromFields(fields)));
		add(fields);

		stream.runOnce();

		assertThat(rows()).isEqualTo(1);
	}

	/** Reads events as another copy of audit-service that then dies without acknowledging them. */
	private List<MapRecord<String, Object, Object>> readAsACopyThatDies() {
		return redis.opsForStream().read(Consumer.from(AuditStream.GROUP, "copy-that-died"),
				StreamReadOptions.empty().count(100), StreamOffset.create(AuditStream.STREAM, ReadOffset.lastConsumed()));
	}

	@Test
	void eventsReadByACopyThatDiedBeforeSavingAreClaimedAndSaved() throws InterruptedException {
		stream.runOnce();
		String callId = UUID.randomUUID().toString();
		add(gatewayEvent(callId, "reader", "notes_search", "allowed"));
		assertThat(readAsACopyThatDies()).hasSize(1);
		assertThat(pending()).isEqualTo(1);

		// Too soon: the other copy may still be working on it.
		assertThat(stream.runOnce()).isZero();
		assertThat(rows()).isZero();

		Thread.sleep(1200);
		double claimedBefore = counter("toolgate_audit_claimed");
		assertThat(stream.runOnce()).isEqualTo(1);

		assertThat(rows()).isEqualTo(1);
		assertThat(pending()).isZero();
		assertThat(streamLength(AuditStream.STREAM)).isZero();
		assertThat(counter("toolgate_audit_claimed") - claimedBefore).isEqualTo(1);
	}

	@Test
	void aCrashAfterSavingButBeforeAcknowledgingStillEndsWithOneRow() throws InterruptedException {
		// The PRD's case: a copy saved the batch, then died before XACK. The
		// event is still pending, so it is claimed and saved a second time.
		stream.runOnce();
		String callId = UUID.randomUUID().toString();
		add(gatewayEvent(callId, "reader", "notes_search", "allowed"));
		List<MapRecord<String, Object, Object>> read = readAsACopyThatDies();
		Map<String, String> fields = new HashMap<>();
		for (Map.Entry<Object, Object> entry : read.get(0).getValue().entrySet()) {
			fields.put(entry.getKey().toString(), entry.getValue().toString());
		}
		store.saveAll(List.of(AuditEvent.fromFields(fields)));

		Thread.sleep(1200);
		stream.runOnce();

		assertThat(rows()).isEqualTo(1);
		assertThat(pending()).isZero();
		assertThat(streamLength(AuditStream.STREAM)).isZero();
	}

	@Test
	void aPendingEventDeletedByHandDoesNotBlockTheRest() throws InterruptedException {
		// Someone deleted pending events with XDEL. Redis still lists them as
		// pending, with no fields. They must not stop later events being saved.
		stream.runOnce();
		String ownId = UUID.randomUUID().toString();
		add(gatewayEvent(ownId, "reader", "notes_search", "allowed"));
		List<MapRecord<String, Object, Object>> own = redis.opsForStream().read(
				Consumer.from(AuditStream.GROUP, "test-copy"), StreamReadOptions.empty().count(100),
				StreamOffset.create(AuditStream.STREAM, ReadOffset.lastConsumed()));
		add(gatewayEvent(UUID.randomUUID().toString(), "reader", "notes_read", "allowed"));
		List<MapRecord<String, Object, Object>> theirs = readAsACopyThatDies();
		redis.opsForStream().delete(AuditStream.STREAM, own.get(0).getId(), theirs.get(0).getId());
		String laterId = UUID.randomUUID().toString();
		add(gatewayEvent(laterId, "reader", "notes_search", "allowed"));

		Thread.sleep(1200);
		for (int round = 0; round < 4; round++) {
			stream.runOnce();
		}

		assertThat(jdbc.queryForList("SELECT call_id::text FROM audit.audit_log", String.class))
				.containsExactly(laterId);
		assertThat(pending()).isZero();
		assertThat(streamLength(AuditStream.STREAM)).isZero();
		assertThat(streamLength(AuditStream.DEAD_STREAM)).isZero();
	}

	@Test
	void whenPostgresFailsNothingIsAcknowledgedAndTheNextRoundSavesIt() {
		add(gatewayEvent(UUID.randomUUID().toString(), "reader", "notes_search", "allowed"));
		jdbc.execute("ALTER TABLE audit.audit_log RENAME TO audit_log_away");
		try {
			assertThatThrownBy(() -> stream.runOnce()).isInstanceOf(RuntimeException.class);
		}
		finally {
			jdbc.execute("ALTER TABLE audit.audit_log_away RENAME TO audit_log");
		}
		assertThat(pending()).isEqualTo(1);
		assertThat(streamLength(AuditStream.STREAM)).isEqualTo(1);

		// Read again from this copy's own pending list, not claimed.
		assertThat(stream.runOnce()).isEqualTo(1);
		assertThat(rows()).isEqualTo(1);
		assertThat(pending()).isZero();
	}

	@Test
	void anEventThatCantBeSavedMovesToTheDeadStreamAndTheRestAreSaved() {
		add(gatewayEvent(UUID.randomUUID().toString(), "reader", "notes_search", "allowed"));
		Map<String, String> broken = gatewayEvent("not-a-uuid", "reader", "notes_search", "allowed");
		add(broken);
		add(gatewayEvent(UUID.randomUUID().toString(), "reader", "notes_search", "allowed"));

		assertThat(stream.runOnce()).isEqualTo(3);

		assertThat(rows()).isEqualTo(2);
		assertThat(streamLength(AuditStream.STREAM)).isZero();
		List<MapRecord<String, Object, Object>> dead = redis.opsForStream().range(AuditStream.DEAD_STREAM,
				org.springframework.data.domain.Range.unbounded());
		assertThat(dead).hasSize(1);
		assertThat(dead.get(0).getValue().get("call_id")).isEqualTo("not-a-uuid");
		assertThat(dead.get(0).getValue().get("problem").toString()).contains("call_id is not a UUID");
	}

	@Test
	void theGroupIsMadeEvenBeforeTheGatewayAddsAnything() {
		// No stream at all yet: a first start before any call.
		redis.delete(AuditStream.STREAM);
		AuditStream firstStart = new AuditStream(redis, store, new io.micrometer.core.instrument.simple.SimpleMeterRegistry(),
				"first-copy", 100, java.time.Duration.ofSeconds(30), java.time.Duration.ofSeconds(10),
				java.time.Duration.ofMillis(200), java.time.Duration.ofSeconds(1), java.time.Clock.systemUTC());
		assertThat(firstStart.runOnce()).isZero();
		assertThat(redis.hasKey(AuditStream.STREAM)).isTrue();
		// And again on a restart, when the group already exists.
		AuditStream restarted = new AuditStream(redis, store, new io.micrometer.core.instrument.simple.SimpleMeterRegistry(),
				"restarted-copy", 100, java.time.Duration.ofSeconds(30), java.time.Duration.ofSeconds(10),
				java.time.Duration.ofMillis(200), java.time.Duration.ofSeconds(1), java.time.Clock.systemUTC());
		assertThat(restarted.runOnce()).isZero();
	}

	@Test
	void aStreamThatDisappearsGetsItsGroupBack() {
		add(gatewayEvent(UUID.randomUUID().toString(), "reader", "notes_search", "allowed"));
		stream.runOnce();
		// What a Redis that lost its data looks like to the reader.
		redis.delete(AuditStream.STREAM);
		assertThatThrownBy(() -> stream.runOnce()).rootCause().hasMessageContaining("NOGROUP");

		add(gatewayEvent(UUID.randomUUID().toString(), "reader", "notes_search", "allowed"));
		assertThat(stream.runOnce()).isEqualTo(1);
		assertThat(rows()).isEqualTo(2);
	}

	@Test
	void theBacklogIsTheNumberOfEventsNotSavedYet() {
		add(gatewayEvent(UUID.randomUUID().toString(), "reader", "notes_search", "allowed"));
		add(gatewayEvent(UUID.randomUUID().toString(), "reader", "notes_search", "allowed"));
		assertThat(meters.get("toolgate_audit_backlog").gauge().value()).isEqualTo(2);
		stream.runOnce();
		assertThat(meters.get("toolgate_audit_backlog").gauge().value()).isZero();
	}

	@Test
	void aBlankConsumerNameRefusesToStart() {
		assertThatThrownBy(() -> new AuditStream(redis, store, new io.micrometer.core.instrument.simple.SimpleMeterRegistry(),
				" ", 100, java.time.Duration.ofSeconds(30), java.time.Duration.ofSeconds(10),
				java.time.Duration.ofMillis(200), java.time.Duration.ofSeconds(1), java.time.Clock.systemUTC()))
			.isInstanceOf(IllegalStateException.class)
			.hasMessageContaining("AUDIT_CONSUMER_NAME");
	}
}
