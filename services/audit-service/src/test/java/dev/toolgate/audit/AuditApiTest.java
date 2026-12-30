package dev.toolgate.audit;

import static org.assertj.core.api.Assertions.assertThat;
import static org.hamcrest.Matchers.containsString;
import static org.hamcrest.Matchers.hasSize;
import static org.hamcrest.Matchers.nullValue;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.context.annotation.Import;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;

import com.jayway.jsonpath.JsonPath;

/** GET /audit through the whole app and a real Postgres. */
@SpringBootTest(properties = {
		"toolgate.audit-token=" + AuditStreamTest.TOKEN,
		"toolgate.audit.start-reading=false",
		"toolgate.audit.consumer-name=test-copy",
		"toolgate.audit.claim-idle=1s",
		"toolgate.audit.claim-every=0s" })
@AutoConfigureMockMvc
@Import(TestServices.class)
class AuditApiTest {

	@Autowired
	private MockMvc mvc;

	@Autowired
	private AuditStore store;

	@Autowired
	private JdbcTemplate jdbc;

	// 09:00 to 09:05 on one day, one row a minute.
	private static final OffsetDateTime START = OffsetDateTime.parse("2026-12-30T09:00:00Z");

	@BeforeEach
	void sixRows() {
		jdbc.execute("TRUNCATE audit.audit_log RESTART IDENTITY");
		List<AuditEvent> events = new ArrayList<>();
		events.add(event(0, "reader", "notes_search", "allowed", null));
		events.add(event(1, "reader", "sql_query", "blocked", "not permitted"));
		events.add(event(2, "analyst", "sql_query", "allowed", null));
		events.add(event(3, "analyst", "tickets_search", "error", "tool error: boom"));
		events.add(event(4, null, null, "blocked", "wrong key"));
		events.add(event(5, "reader", "notes_read", "allowed", null));
		store.saveAll(events);
	}

	private static AuditEvent event(int minute, String agent, String tool, String outcome, String reason) {
		return new AuditEvent(UUID.randomUUID(), START.plusMinutes(minute), agent, "tools/call", tool, outcome, reason, 2.5, 10);
	}

	private static MockHttpServletRequestBuilder withToken(MockHttpServletRequestBuilder request) {
		return request.header("Authorization", "Bearer " + AuditStreamTest.TOKEN);
	}

	@Test
	void noTokenOrAWrongOneIsRefused() throws Exception {
		mvc.perform(get("/audit")).andExpect(status().isUnauthorized())
			.andExpect(jsonPath("$.error").value(containsString("AUDIT_TOKEN")));
		mvc.perform(get("/audit").header("Authorization", "Bearer wrong-token-0123456789abcdef0123456789"))
			.andExpect(status().isUnauthorized());
	}

	@Test
	void everythingNewestFirst() throws Exception {
		mvc.perform(withToken(get("/audit")))
			.andExpect(status().isOk())
			.andExpect(jsonPath("$.items", hasSize(6)))
			.andExpect(jsonPath("$.items[0].tool").value("notes_read"))
			.andExpect(jsonPath("$.items[5].tool").value("notes_search"))
			.andExpect(jsonPath("$.items[0].call_id").isString())
			.andExpect(jsonPath("$.items[0].duration_ms").value(2.5))
			.andExpect(jsonPath("$.next_cursor").value(nullValue()));
	}

	@Test
	void findTheBlockedCallsOfOneAgent() throws Exception {
		mvc.perform(withToken(get("/audit").param("agent", "reader").param("outcome", "blocked")))
			.andExpect(status().isOk())
			.andExpect(jsonPath("$.items", hasSize(1)))
			.andExpect(jsonPath("$.items[0].tool").value("sql_query"))
			.andExpect(jsonPath("$.items[0].reason").value("not permitted"));
	}

	@Test
	void aNulInASearchFindsTheRowsSavedWithIt() throws Exception {
		// Postgres refuses NUL in text, so events are saved with it written as
		// \0. A search with a NUL must find those rows, not look like an outage.
		Map<String, String> fields = AuditStreamTest.gatewayEvent(UUID.randomUUID().toString(), "re\0ader", "notes\0search", "allowed");
		store.saveAll(List.of(AuditEvent.fromFields(fields)));

		mvc.perform(withToken(get("/audit").param("agent", "re\0ader").param("tool", "notes\0search")))
			.andExpect(status().isOk())
			.andExpect(jsonPath("$.items", hasSize(1)))
			.andExpect(jsonPath("$.items[0].agent").value("re\\0ader"));
	}

	@Test
	void filterByTool() throws Exception {
		mvc.perform(withToken(get("/audit").param("tool", "sql_query")))
			.andExpect(jsonPath("$.items", hasSize(2)))
			.andExpect(jsonPath("$.items[0].agent").value("analyst"))
			.andExpect(jsonPath("$.items[1].agent").value("reader"));
	}

	@Test
	void filterByTimeFromIsIncludedToIsNot() throws Exception {
		mvc.perform(withToken(get("/audit").param("from", "2026-12-30T09:01:00Z").param("to", "2026-12-30T09:03:00Z")))
			.andExpect(jsonPath("$.items", hasSize(2)))
			.andExpect(jsonPath("$.items[0].tool").value("sql_query"))
			.andExpect(jsonPath("$.items[0].agent").value("analyst"))
			.andExpect(jsonPath("$.items[1].agent").value("reader"));
		// Any offset works, not only Z.
		mvc.perform(withToken(get("/audit").param("from", "2026-12-30T04:04:00-05:00")))
			.andExpect(jsonPath("$.items", hasSize(2)));
	}

	@Test
	void pagesFollowEachOtherWithNoGapAndNoRepeat() throws Exception {
		List<String> seen = new ArrayList<>();
		String cursor = null;
		int pages = 0;
		do {
			MockHttpServletRequestBuilder request = withToken(get("/audit").param("limit", "4"));
			if (cursor != null) {
				request = request.param("cursor", cursor);
			}
			MvcResult result = mvc.perform(request).andExpect(status().isOk()).andReturn();
			String body = result.getResponse().getContentAsString();
			List<String> callIds = JsonPath.read(body, "$.items[*].call_id");
			seen.addAll(callIds);
			cursor = JsonPath.read(body, "$.next_cursor");
			pages++;
		}
		while (cursor != null);
		assertThat(pages).isEqualTo(2);
		assertThat(seen).hasSize(6).doesNotHaveDuplicates();
	}

	@Test
	void rowsWithTheSameTimeArePagedByIdWithoutLosingAny() throws Exception {
		jdbc.execute("TRUNCATE audit.audit_log RESTART IDENTITY");
		List<AuditEvent> sameMinute = new ArrayList<>();
		for (int i = 0; i < 5; i++) {
			sameMinute.add(event(0, "reader", "notes_search", "allowed", null));
		}
		store.saveAll(sameMinute);
		MvcResult first = mvc.perform(withToken(get("/audit").param("limit", "3"))).andReturn();
		String cursor = JsonPath.read(first.getResponse().getContentAsString(), "$.next_cursor");
		mvc.perform(withToken(get("/audit").param("limit", "3").param("cursor", cursor)))
			.andExpect(jsonPath("$.items", hasSize(2)))
			.andExpect(jsonPath("$.items[0].id").value(2))
			.andExpect(jsonPath("$.items[1].id").value(1));
	}

	@Test
	void badSettingsGetAClearAnswer() throws Exception {
		mvc.perform(withToken(get("/audit").param("outcome", "maybe"))).andExpect(status().isBadRequest())
			.andExpect(jsonPath("$.error").value(containsString("outcome must be")));
		mvc.perform(withToken(get("/audit").param("limit", "0"))).andExpect(status().isBadRequest());
		mvc.perform(withToken(get("/audit").param("limit", "501"))).andExpect(status().isBadRequest());
		mvc.perform(withToken(get("/audit").param("limit", "ten"))).andExpect(status().isBadRequest())
			.andExpect(jsonPath("$.error").value(containsString("limit must be")));
		mvc.perform(withToken(get("/audit").param("from", "yesterday"))).andExpect(status().isBadRequest())
			.andExpect(jsonPath("$.error").value(containsString("from must be")));
		// A time with no offset is ambiguous, so it is refused too.
		mvc.perform(withToken(get("/audit").param("to", "2026-12-30T09:00:00"))).andExpect(status().isBadRequest());
		for (String cursor : List.of("nonsense", "", "bm8tY29tbWE", "MjAyNi0xMi0zMFQwOTowMFosYWJj")) {
			mvc.perform(withToken(get("/audit").param("cursor", cursor))).andExpect(status().isBadRequest())
				.andExpect(jsonPath("$.error").value(containsString("cursor")));
		}
	}

	@Test
	void onlyGetIsAllowed() throws Exception {
		mvc.perform(withToken(post("/audit"))).andExpect(status().isMethodNotAllowed());
	}

	@Test
	void postgresDownIsA503() throws Exception {
		jdbc.execute("ALTER TABLE audit.audit_log RENAME TO audit_log_away");
		try {
			mvc.perform(withToken(get("/audit"))).andExpect(status().isServiceUnavailable())
				.andExpect(jsonPath("$.error").value(containsString("try again")));
		}
		finally {
			jdbc.execute("ALTER TABLE audit.audit_log_away RENAME TO audit_log");
		}
	}
}
