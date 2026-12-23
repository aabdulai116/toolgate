package dev.toolgate.admin;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.time.Instant;
import java.util.List;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.data.jpa.test.autoconfigure.DataJpaTest;
import org.springframework.boot.jdbc.test.autoconfigure.AutoConfigureTestDatabase;
import org.springframework.context.annotation.Import;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.jdbc.core.JdbcTemplate;

/**
 * Runs the Flyway migration on a real Postgres and checks the tables and the
 * Java classes agree. Each test runs in a transaction that is rolled back.
 */
@DataJpaTest
@AutoConfigureTestDatabase(replace = AutoConfigureTestDatabase.Replace.NONE)
@Import(TestDatabase.class)
class AgentRepositoryTest {

	@Autowired
	private AgentRepository agents;

	@Autowired
	private AgentKeyRepository keys;

	@Autowired
	private JdbcTemplate jdbc;

	@Test
	void savesAnAgentWithToolsAndFindsItByName() {
		Agent agent = new Agent("reader", 30, Instant.now());
		agent.replaceTools(List.of("notes_search", "notes_*"));
		agents.saveAndFlush(agent);

		Agent found = agents.findByName("reader").orElseThrow();
		assertThat(found.getCallsPerMinute()).isEqualTo(30);
		// Sorted, whatever order they were given in.
		assertThat(found.getTools()).containsExactly("notes_*", "notes_search");
		assertThat(agents.existsByName("reader")).isTrue();
		assertThat(agents.existsByName("nobody")).isFalse();
	}

	@Test
	void namesAreUnique() {
		agents.saveAndFlush(new Agent("reader", 30, Instant.now()));
		assertThatThrownBy(() -> agents.saveAndFlush(new Agent("reader", 60, Instant.now())))
				.isInstanceOf(DataIntegrityViolationException.class);
	}

	@Test
	void keyHashesAreUnique() {
		Agent agent = agents.saveAndFlush(new Agent("reader", 30, Instant.now()));
		String hash = KeyMaker.sha256Hex("tg_example");
		keys.saveAndFlush(new AgentKey(agent, hash, Instant.now()));
		assertThatThrownBy(() -> keys.saveAndFlush(new AgentKey(agent, hash, Instant.now())))
				.isInstanceOf(DataIntegrityViolationException.class);
	}

	// The API checks these too, but the database is the last line: a bad row
	// added by hand or by a bug still can't get in. One refused insert per
	// test, because after a refusal Postgres refuses the rest of the transaction.
	@Test
	void theDatabaseRefusesABadName() {
		assertThatThrownBy(() -> jdbc.update("INSERT INTO admin.agents (name, calls_per_minute) VALUES ('Reader', 30)"))
				.isInstanceOf(DataIntegrityViolationException.class);
	}

	@Test
	void theDatabaseRefusesAZeroRateLimit() {
		assertThatThrownBy(() -> jdbc.update("INSERT INTO admin.agents (name, calls_per_minute) VALUES ('reader', 0)"))
				.isInstanceOf(DataIntegrityViolationException.class);
	}

	@Test
	void theDatabaseRefusesABadHash() {
		Long id = agents.saveAndFlush(new Agent("reader", 30, Instant.now())).getId();
		assertThatThrownBy(() -> jdbc.update("INSERT INTO admin.agent_keys (agent_id, key_sha256) VALUES (?, 'not-a-hash')", id))
				.isInstanceOf(DataIntegrityViolationException.class);
	}

	@Test
	void theDatabaseRefusesABadPattern() {
		Long id = agents.saveAndFlush(new Agent("reader", 30, Instant.now())).getId();
		assertThatThrownBy(() -> jdbc.update("INSERT INTO admin.agent_tools (agent_id, pattern) VALUES (?, 'notes [x]')", id))
				.isInstanceOf(DataIntegrityViolationException.class);
	}

	@Test
	void aTurnedOffKeyKeepsItsRowAndTime() {
		Agent agent = agents.saveAndFlush(new Agent("reader", 30, Instant.now()));
		AgentKey key = keys.saveAndFlush(new AgentKey(agent, KeyMaker.sha256Hex("tg_example"), Instant.now()));
		assertThat(key.isActive()).isTrue();

		Instant when = Instant.parse("2026-12-23T12:00:00Z");
		key.turnOff(when);
		keys.saveAndFlush(key);

		Instant stored = jdbc.queryForObject("SELECT turned_off_at FROM admin.agent_keys WHERE id = ?",
				(row, number) -> row.getTimestamp(1).toInstant(), key.getId());
		assertThat(stored).isEqualTo(when);
	}
}
