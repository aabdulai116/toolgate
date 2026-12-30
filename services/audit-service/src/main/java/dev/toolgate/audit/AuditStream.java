package dev.toolgate.audit;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.SmartLifecycle;
import org.springframework.data.domain.Range;
import org.springframework.data.redis.RedisSystemException;
import org.springframework.data.redis.connection.RedisStreamCommands.XClaimOptions;
import org.springframework.data.redis.connection.RedisStreamCommands.XDelOptions;
import org.springframework.data.redis.connection.stream.Consumer;
import org.springframework.data.redis.connection.stream.MapRecord;
import org.springframework.data.redis.connection.stream.PendingMessage;
import org.springframework.data.redis.connection.stream.PendingMessages;
import org.springframework.data.redis.connection.stream.ReadOffset;
import org.springframework.data.redis.connection.stream.RecordId;
import org.springframework.data.redis.connection.stream.StreamOffset;
import org.springframework.data.redis.connection.stream.StreamReadOptions;
import org.springframework.data.redis.core.RedisCallback;
import org.springframework.data.redis.core.StreamOperations;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.stereotype.Component;

import dev.toolgate.audit.AuditEvent.BadEventException;

/**
 * Reads the gateway's audit events from the Redis stream "audit" and saves
 * them to Postgres.
 *
 * Each round reads up to a batch of events as a member of the consumer group,
 * saves them with one batch insert, and only then acknowledges and deletes
 * them (XACKDEL). If this service dies between the read and the
 * acknowledgement, the events stay in the group's pending list; a later round,
 * here or after a restart, claims them (XPENDING, then XCLAIM) and saves them
 * again. Saving twice is harmless because call_id is unique (see AuditStore).
 *
 * The events are deleted once saved, so the stream holds only events not yet
 * in Postgres, and its length is the backlog. Nothing ever trims it (no
 * MAXLEN), because trimming could drop events nobody has saved.
 *
 * The loop runs on its own thread, started and stopped with the application.
 * A plain loop instead of Spring's StreamMessageListenerContainer, because the
 * container hands over one record at a time, and this saves and acknowledges
 * a whole batch at once.
 */
@Component
public class AuditStream implements SmartLifecycle {

	public static final String STREAM = "audit";
	public static final String GROUP = "audit-service";
	// Events that can't be saved (a gateway bug) are moved here, so they don't
	// block the stream forever, and stay for a person to look at.
	public static final String DEAD_STREAM = "audit-dead";

	private static final Logger logger = LoggerFactory.getLogger(AuditStream.class);

	private final StringRedisTemplate redis;
	private final StreamOperations<String, Object, Object> streams;
	private final AuditStore store;
	private final Consumer consumer;
	private final int batchSize;
	private final Duration claimIdle;
	private final Duration claimEvery;
	private final Duration emptyPause;
	private final Duration errorPause;
	private final Clock clock;
	private final Counter saved;
	private final Counter repeated;
	private final Counter claimed;
	private final Counter dead;
	private final Counter failedRounds;

	private boolean groupReady = false;
	private Instant nextClaim = Instant.EPOCH;
	private volatile boolean running = false;
	private Thread worker;

	@Autowired
	public AuditStream(
			StringRedisTemplate redis,
			AuditStore store,
			MeterRegistry meters,
			@Value("${toolgate.audit.consumer-name}") String consumerName,
			@Value("${toolgate.audit.batch-size:100}") int batchSize,
			@Value("${toolgate.audit.claim-idle:30s}") Duration claimIdle,
			@Value("${toolgate.audit.claim-every:10s}") Duration claimEvery,
			@Value("${toolgate.audit.empty-pause:200ms}") Duration emptyPause,
			@Value("${toolgate.audit.error-pause:1s}") Duration errorPause) {
		this(redis, store, meters, consumerName, batchSize, claimIdle, claimEvery, emptyPause, errorPause, Clock.systemUTC());
	}

	AuditStream(StringRedisTemplate redis, AuditStore store, MeterRegistry meters, String consumerName, int batchSize,
			Duration claimIdle, Duration claimEvery, Duration emptyPause, Duration errorPause, Clock clock) {
		if (consumerName == null || consumerName.isBlank()) {
			throw new IllegalStateException("set AUDIT_CONSUMER_NAME, or HOSTNAME, to name this copy in the consumer group");
		}
		if (batchSize < 1) {
			throw new IllegalStateException("toolgate.audit.batch-size must be at least 1");
		}
		this.redis = redis;
		this.streams = redis.opsForStream();
		this.store = store;
		this.consumer = Consumer.from(GROUP, consumerName);
		this.batchSize = batchSize;
		this.claimIdle = claimIdle;
		this.claimEvery = claimEvery;
		this.emptyPause = emptyPause;
		this.errorPause = errorPause;
		this.clock = clock;
		this.saved = Counter.builder("toolgate_audit_saved").description("Audit events saved as new rows in Postgres.").register(meters);
		this.repeated = Counter.builder("toolgate_audit_repeated")
			.description("Audit events that were already in Postgres, so saving them again added no row.")
			.register(meters);
		this.claimed = Counter.builder("toolgate_audit_claimed")
			.description("Audit events taken back from the pending list of a copy that stopped before acknowledging them.")
			.register(meters);
		this.dead = Counter.builder("toolgate_audit_dead")
			.description("Audit events that could not be saved and were moved to the audit-dead stream.")
			.register(meters);
		this.failedRounds = Counter.builder("toolgate_audit_failed_rounds")
			.description("Rounds that failed, most often because Redis or Postgres was down. They are retried.")
			.register(meters);
		// The backlog: events on the stream that are not in Postgres yet. It
		// is read from Redis on each Prometheus scrape. -1 means Redis could
		// not be asked, which an alert can tell apart from 0.
		Gauge.builder("toolgate_audit_backlog", this, AuditStream::backlog)
			.description("Audit events waiting in the Redis stream to be saved. -1 when Redis can't be asked.")
			.register(meters);
	}

	double backlog() {
		try {
			Long size = streams.size(STREAM);
			if (size == null) {
				return -1;
			}
			return size;
		}
		catch (RuntimeException error) {
			return -1;
		}
	}

	/**
	 * One round. Returns how many events it took off the stream (saved, already
	 * there, or moved to audit-dead). Package-visible so the tests can run the
	 * loop one step at a time.
	 */
	int runOnce() {
		try {
			return takeABatch();
		}
		catch (RedisSystemException error) {
			if (messageContains(error, "NOGROUP")) {
				// The stream or the group is gone: Redis lost its data, or
				// someone deleted the key. Make the group again next round
				// instead of failing every round from now on.
				logger.warn("consumer group {} is gone from stream {}; making it again", GROUP, STREAM);
				groupReady = false;
			}
			throw error;
		}
	}

	private int takeABatch() {
		makeGroupIfNeeded();
		// First, our own events read in an earlier round but never
		// acknowledged, for example because Postgres was down. Reading from
		// ID 0 returns this copy's pending list instead of new events.
		List<MapRecord<String, Object, Object>> batch = read(ReadOffset.from("0"));
		if (batch.isEmpty()) {
			batch = claimFromStoppedCopies();
		}
		if (batch.isEmpty()) {
			batch = read(ReadOffset.lastConsumed());
		}
		if (batch.isEmpty()) {
			return 0;
		}
		return saveAndRemove(batch);
	}

	private void makeGroupIfNeeded() {
		if (groupReady) {
			return;
		}
		try {
			// From ID 0, so events added before the group existed are saved
			// too. MKSTREAM makes the stream if the gateway hasn't yet.
			redis.execute((RedisCallback<String>) connection -> connection.streamCommands()
				.xGroupCreate(STREAM.getBytes(), GROUP, ReadOffset.from("0"), true));
			logger.info("made consumer group {} on stream {}", GROUP, STREAM);
		}
		catch (RedisSystemException error) {
			if (!messageContains(error, "BUSYGROUP")) {
				throw error;
			}
			// The group is already there: a restart, or another copy made it.
		}
		groupReady = true;
	}

	private List<MapRecord<String, Object, Object>> read(ReadOffset offset) {
		// No BLOCK: a blocking read takes its own new Redis connection for
		// each call in Spring Data Redis. Instead, an empty read pauses a
		// moment in run().
		StreamReadOptions options = StreamReadOptions.empty().count(batchSize);
		List<MapRecord<String, Object, Object>> records = streams.read(consumer, options, StreamOffset.create(STREAM, offset));
		if (records == null) {
			return List.of();
		}
		return records;
	}

	private List<MapRecord<String, Object, Object>> claimFromStoppedCopies() {
		Instant now = clock.instant();
		if (now.isBefore(nextClaim)) {
			return List.of();
		}
		nextClaim = now.plus(claimEvery);
		// Only events nobody has touched for claimIdle: a copy that is alive
		// acknowledges its batch within a second or so, and must not have it
		// taken away.
		PendingMessages pending = streams.pending(STREAM, GROUP, Range.unbounded(), batchSize, claimIdle);
		if (pending.isEmpty()) {
			return List.of();
		}
		List<RecordId> ids = new ArrayList<>();
		for (PendingMessage message : pending) {
			ids.add(message.getId());
		}
		List<MapRecord<String, Object, Object>> records = streams.claim(STREAM, GROUP, consumer.getName(),
				XClaimOptions.minIdle(claimIdle).ids(ids));
		if (records == null) {
			return List.of();
		}
		if (!records.isEmpty()) {
			logger.info("took back {} audit events that another copy read but never acknowledged", records.size());
			claimed.increment(records.size());
		}
		return records;
	}

	private int saveAndRemove(List<MapRecord<String, Object, Object>> batch) {
		List<AuditEvent> events = new ArrayList<>();
		List<RecordId> done = new ArrayList<>();
		for (MapRecord<String, Object, Object> record : batch) {
			if (record.getValue() == null || record.getValue().isEmpty()) {
				// A pending entry that was deleted from the stream by hand
				// (XDEL, XTRIM) comes back with no fields. There is nothing to
				// save, and it isn't a broken gateway event, so it doesn't belong
				// in the dead stream either: acknowledge it and move on.
				logger.warn("audit event {} was deleted from the stream before it was saved", record.getId().getValue());
				done.add(record.getId());
				continue;
			}
			Map<String, String> fields = new HashMap<>();
			for (Map.Entry<Object, Object> entry : record.getValue().entrySet()) {
				fields.put(String.valueOf(entry.getKey()), String.valueOf(entry.getValue()));
			}
			try {
				events.add(AuditEvent.fromFields(fields));
			}
			catch (BadEventException error) {
				moveToDeadStream(record.getId(), fields, error.getMessage());
			}
			done.add(record.getId());
		}
		// If this throws (Postgres down), nothing is acknowledged, and the
		// next round reads the same events again from our pending list.
		int added = store.saveAll(events);
		saved.increment(added);
		repeated.increment(events.size() - added);
		streams.acknowledgeAndDelete(STREAM, GROUP, XDelOptions.defaults(), done.toArray(new RecordId[0]));
		return batch.size();
	}

	private void moveToDeadStream(RecordId id, Map<String, String> fields, String problem) {
		Map<String, String> copy = new HashMap<>(fields);
		copy.put("problem", problem);
		copy.put("original_id", id.getValue());
		streams.add(DEAD_STREAM, copy);
		dead.increment();
		logger.error("audit event {} can't be saved ({}); moved it to the {} stream", id.getValue(), problem, DEAD_STREAM);
	}

	private static boolean messageContains(Throwable error, String text) {
		Throwable current = error;
		while (current != null) {
			if (current.getMessage() != null && current.getMessage().contains(text)) {
				return true;
			}
			current = current.getCause();
		}
		return false;
	}

	private void run() {
		while (running) {
			try {
				int taken = runOnce();
				if (taken == 0) {
					pause(emptyPause);
				}
			}
			catch (RuntimeException error) {
				// Most often Redis or Postgres is down. Nothing was
				// acknowledged, so nothing is lost; try again shortly.
				failedRounds.increment();
				logger.warn("could not save audit events, trying again in {}: {}", errorPause, error.toString());
				pause(errorPause);
			}
		}
	}

	private void pause(Duration duration) {
		try {
			Thread.sleep(duration);
		}
		catch (InterruptedException error) {
			Thread.currentThread().interrupt();
			running = false;
		}
	}

	@Override
	public void start() {
		running = true;
		worker = Thread.ofPlatform().name("audit-stream").start(this::run);
	}

	@Override
	public void stop() {
		// Let the round in progress finish, so a normal shutdown (a rolling
		// upgrade) leaves nothing pending. A kill skips this, and the claim
		// above covers it.
		running = false;
		if (worker == null) {
			return;
		}
		try {
			worker.join(Duration.ofSeconds(10));
		}
		catch (InterruptedException error) {
			Thread.currentThread().interrupt();
		}
	}

	@Override
	public boolean isRunning() {
		return running;
	}

	// Not started on its own in tests that set this to false, so they can
	// call runOnce() themselves.
	@Value("${toolgate.audit.start-reading:true}")
	private boolean startReading = true;

	@Override
	public boolean isAutoStartup() {
		return startReading;
	}
}
