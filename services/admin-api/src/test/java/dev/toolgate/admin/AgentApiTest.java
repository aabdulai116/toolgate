package dev.toolgate.admin;

import static org.assertj.core.api.Assertions.assertThat;
import static org.hamcrest.Matchers.contains;
import static org.hamcrest.Matchers.containsString;
import static org.hamcrest.Matchers.hasSize;
import static org.hamcrest.Matchers.matchesPattern;
import static org.hamcrest.Matchers.not;
import static org.hamcrest.Matchers.nullValue;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.util.List;
import java.util.Map;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.context.annotation.Import;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;

import com.jayway.jsonpath.JsonPath;

/** Every address and its errors, through the whole app and a real Postgres. */
@SpringBootTest(properties = "toolgate.admin-token=" + AgentApiTest.TOKEN)
@AutoConfigureMockMvc
@Import(TestDatabase.class)
class AgentApiTest {

	static final String TOKEN = "test-admin-token-0123456789abcdef0123456789";

	@Autowired
	private MockMvc mvc;

	@Autowired
	private JdbcTemplate jdbc;

	@BeforeEach
	void emptyTables() {
		jdbc.execute("TRUNCATE admin.agent_tools, admin.agent_keys, admin.agents, admin.admin_log RESTART IDENTITY");
	}

	private static MockHttpServletRequestBuilder withToken(MockHttpServletRequestBuilder request) {
		return request.header("Authorization", "Bearer " + TOKEN);
	}

	private static MockHttpServletRequestBuilder json(MockHttpServletRequestBuilder request, String body) {
		return withToken(request).contentType(MediaType.APPLICATION_JSON).content(body);
	}

	private void createAgent(String name, int callsPerMinute) throws Exception {
		String body = "{\"name\": \"" + name + "\", \"calls_per_minute\": " + callsPerMinute + "}";
		mvc.perform(json(post("/agents"), body)).andExpect(status().isCreated());
	}

	private long createKey(String name) throws Exception {
		MvcResult result = mvc.perform(withToken(post("/agents/" + name + "/keys")))
				.andExpect(status().isCreated())
				.andReturn();
		Number id = JsonPath.read(result.getResponse().getContentAsString(), "$.id");
		return id.longValue();
	}

	private List<Map<String, Object>> adminLog() {
		return jdbc.queryForList("SELECT action, agent, detail FROM admin.admin_log ORDER BY id");
	}

	// --- the admin token ---

	@Test
	void everyAddressNeedsTheToken() throws Exception {
		List<MockHttpServletRequestBuilder> requests = List.of(
				get("/agents"),
				post("/agents"),
				put("/agents/reader/tools"),
				put("/agents/reader/rate-limit"),
				post("/agents/reader/keys"),
				delete("/keys/1"),
				get("/no-such-address"),
				get("/actuator/env"));
		for (MockHttpServletRequestBuilder request : requests) {
			mvc.perform(request)
					.andExpect(status().isUnauthorized())
					.andExpect(jsonPath("$.error").value(containsString("admin token")));
		}
	}

	@Test
	void aWrongTokenIsRefused() throws Exception {
		mvc.perform(get("/agents").header("Authorization", "Bearer " + TOKEN + "x")).andExpect(status().isUnauthorized());
		mvc.perform(get("/agents").header("Authorization", "Bearer " + TOKEN.substring(1))).andExpect(status().isUnauthorized());
		mvc.perform(get("/agents").header("Authorization", TOKEN)).andExpect(status().isUnauthorized());
		mvc.perform(get("/agents").header("Authorization", "Basic " + TOKEN)).andExpect(status().isUnauthorized());
		mvc.perform(get("/agents").header("Authorization", "Bearer ")).andExpect(status().isUnauthorized());
	}

	@Test
	void healthNeedsNoTokenAndSaysOnlyUp() throws Exception {
		mvc.perform(get("/actuator/health"))
				.andExpect(status().isOk())
				.andExpect(jsonPath("$.status").value("UP"))
				.andExpect(jsonPath("$.components").doesNotExist());
	}

	// Kubernetes calls these two without a token; see k8s/apps/admin-api.yaml.
	@Test
	void probesNeedNoTokenAndSayOnlyUp() throws Exception {
		mvc.perform(get("/actuator/health/liveness"))
				.andExpect(status().isOk())
				.andExpect(jsonPath("$.status").value("UP"))
				.andExpect(jsonPath("$.components").doesNotExist());
		mvc.perform(get("/actuator/health/readiness"))
				.andExpect(status().isOk())
				.andExpect(jsonPath("$.status").value("UP"))
				.andExpect(jsonPath("$.components").doesNotExist());
	}

	@Test
	void pathTricksAroundHealthStillNeedTheToken() throws Exception {
		mvc.perform(get("/actuator/health/../../agents")).andExpect(status().isUnauthorized());
		mvc.perform(get("/actuator/health/liveness/../../../agents")).andExpect(status().isUnauthorized());
		mvc.perform(get("/actuator/health/livenessx")).andExpect(status().isUnauthorized());
		mvc.perform(get("/actuator/health/ping")).andExpect(status().isUnauthorized());
		mvc.perform(post("/actuator/health")).andExpect(status().isUnauthorized());
		mvc.perform(post("/actuator/health/readiness")).andExpect(status().isUnauthorized());
	}

	@Test
	void otherActuatorEndpointsAreNotExposedEvenWithTheToken() throws Exception {
		mvc.perform(withToken(get("/actuator/env"))).andExpect(status().isNotFound());
		mvc.perform(withToken(get("/actuator/beans"))).andExpect(status().isNotFound());
	}

	// --- POST /agents and GET /agents ---

	@Test
	void createsAnAgentAndListsIt() throws Exception {
		mvc.perform(json(post("/agents"), "{\"name\": \"reader\", \"calls_per_minute\": 30}"))
				.andExpect(status().isCreated())
				.andExpect(jsonPath("$.name").value("reader"))
				.andExpect(jsonPath("$.calls_per_minute").value(30))
				.andExpect(jsonPath("$.tools", hasSize(0)))
				.andExpect(jsonPath("$.keys", hasSize(0)))
				.andExpect(jsonPath("$.created_at").isString());

		createAgent("analyst", 60);

		// Sorted by name.
		mvc.perform(withToken(get("/agents")))
				.andExpect(status().isOk())
				.andExpect(jsonPath("$[*].name", contains("analyst", "reader")));
	}

	@Test
	void aTakenNameGives409() throws Exception {
		createAgent("reader", 30);
		mvc.perform(json(post("/agents"), "{\"name\": \"reader\", \"calls_per_minute\": 10}"))
				.andExpect(status().isConflict())
				.andExpect(jsonPath("$.error").value("agent 'reader' already exists"));
	}

	@Test
	void badAgentInputGives400() throws Exception {
		String[] bodies = {
				"{\"name\": \"Reader\", \"calls_per_minute\": 30}",
				"{\"name\": \"\", \"calls_per_minute\": 30}",
				"{\"name\": \"1reader\", \"calls_per_minute\": 30}",
				"{\"name\": \"reader bot\", \"calls_per_minute\": 30}",
				"{\"name\": \"" + "a".repeat(65) + "\", \"calls_per_minute\": 30}",
				"{\"calls_per_minute\": 30}",
				"{\"name\": \"reader\"}",
				"{\"name\": \"reader\", \"calls_per_minute\": 0}",
				"{\"name\": \"reader\", \"calls_per_minute\": -5}",
				"{\"name\": \"reader\", \"calls_per_minute\": 100001}",
		};
		for (String body : bodies) {
			mvc.perform(json(post("/agents"), body))
					.andExpect(status().isBadRequest())
					.andExpect(jsonPath("$.error").isString());
		}
		assertThat(jdbc.queryForObject("SELECT count(*) FROM admin.agents", Integer.class)).isZero();
	}

	@Test
	void errorsNameTheFieldAsTheJsonDoes() throws Exception {
		mvc.perform(json(post("/agents"), "{\"name\": \"reader\", \"calls_per_minute\": 0}"))
				.andExpect(jsonPath("$.error").value("calls_per_minute must be at least 1"));
	}

	@Test
	void bodiesThatArentTheRightJsonGive400() throws Exception {
		String[] bodies = {
				"not json",
				"",
				"[]",
				"{\"name\": \"reader\", \"calls_per_minute\": 99999999999}",
				"{\"name\": \"reader\", \"calls_per_minute\": \"lots\"}",
		};
		for (String body : bodies) {
			mvc.perform(json(post("/agents"), body)).andExpect(status().isBadRequest());
		}
	}

	@Test
	void jsonThatWouldBeReadLooselyIsRefused() throws Exception {
		String[] bodies = {
				// 1.5 would be cut to 1 without a word.
				"{\"name\": \"reader\", \"calls_per_minute\": 1.5}",
				// Text that looks like a number.
				"{\"name\": \"reader\", \"calls_per_minute\": \"5\"}",
				// Which name was meant?
				"{\"name\": \"reader\", \"name\": \"other\", \"calls_per_minute\": 5}",
				// tools isn't set here; ignoring it would let the admin think it was.
				"{\"name\": \"reader\", \"calls_per_minute\": 5, \"tools\": [\"*\"]}",
				"{\"name\": \"reader\", \"calls_per_minuet\": 5}",
				// A second JSON value after the first.
				"{\"name\": \"reader\", \"calls_per_minute\": 5} {\"name\": \"other\"}",
		};
		for (String body : bodies) {
			mvc.perform(json(post("/agents"), body)).andExpect(status().isBadRequest());
		}
		assertThat(jdbc.queryForObject("SELECT count(*) FROM admin.agents", Integer.class)).isZero();
	}

	@Test
	void hugeBodiesAreRefused() throws Exception {
		String padding = "x".repeat(100_000);
		String body = "{\"name\": \"reader\", \"calls_per_minute\": 5, \"pad\": \"" + padding + "\"}";
		mvc.perform(json(post("/agents"), body))
				.andExpect(status().isBadRequest())
				.andExpect(jsonPath("$.error").value("the request body is too large"));
	}

	@Test
	void anUnknownFieldIsNamedInTheError() throws Exception {
		mvc.perform(json(post("/agents"), "{\"name\": \"reader\", \"calls_per_minute\": 5, \"tools\": [\"*\"]}"))
				.andExpect(jsonPath("$.error").value("unknown field 'tools'"));
	}

	@Test
	void wrongContentTypeAndMethodAnswerInTheSameShape() throws Exception {
		mvc.perform(withToken(post("/agents")).contentType(MediaType.TEXT_PLAIN).content("{}"))
				.andExpect(status().isUnsupportedMediaType())
				.andExpect(jsonPath("$.error").value("send the body as JSON, with Content-Type: application/json"));
		mvc.perform(withToken(org.springframework.test.web.servlet.request.MockMvcRequestBuilders.patch("/agents")))
				.andExpect(status().isMethodNotAllowed())
				.andExpect(jsonPath("$.error").value("PATCH is not allowed here"));
	}

	// --- PUT /agents/{name}/tools ---

	@Test
	void setsToolsSortedWithoutRepeats() throws Exception {
		createAgent("reader", 30);
		mvc.perform(json(put("/agents/reader/tools"), "{\"tools\": [\"sql_query\", \"notes_*\", \"notes_*\"]}"))
				.andExpect(status().isOk())
				.andExpect(jsonPath("$.tools", contains("notes_*", "sql_query")));

		// A second PUT replaces the list; it doesn't add to it.
		mvc.perform(json(put("/agents/reader/tools"), "{\"tools\": [\"tickets_get\"]}"))
				.andExpect(jsonPath("$.tools", contains("tickets_get")));

		// An empty list is allowed: the agent then sees no tools.
		mvc.perform(json(put("/agents/reader/tools"), "{\"tools\": []}"))
				.andExpect(status().isOk())
				.andExpect(jsonPath("$.tools", hasSize(0)));
	}

	@Test
	void toolsForAnUnknownAgentGive404() throws Exception {
		mvc.perform(json(put("/agents/nobody/tools"), "{\"tools\": [\"notes_*\"]}"))
				.andExpect(status().isNotFound())
				.andExpect(jsonPath("$.error").value("agent 'nobody' not found"));
	}

	@Test
	void badToolsGive400() throws Exception {
		createAgent("reader", 30);
		StringBuilder tooMany = new StringBuilder("{\"tools\": [");
		for (int i = 0; i < 101; i++) {
			if (i > 0) {
				tooMany.append(", ");
			}
			tooMany.append("\"tool_").append(i).append("\"");
		}
		tooMany.append("]}");
		String[] bodies = {
				"{\"tools\": [\"notes search\"]}",
				"{\"tools\": [\"\"]}",
				"{\"tools\": [\"[!x]*\"]}",
				"{\"tools\": [null]}",
				"{\"tools\": [\"" + "a".repeat(101) + "\"]}",
				"{\"tools\": null}",
				"{}",
				tooMany.toString(),
		};
		for (String body : bodies) {
			mvc.perform(json(put("/agents/reader/tools"), body)).andExpect(status().isBadRequest());
		}
		mvc.perform(json(put("/agents/reader/tools"), "{\"tools\": [\"notes search\"]}"))
				.andExpect(jsonPath("$.error").value(containsString("tools[0] must be")));
	}

	// --- PUT /agents/{name}/rate-limit ---

	@Test
	void setsTheRateLimit() throws Exception {
		createAgent("reader", 30);
		mvc.perform(json(put("/agents/reader/rate-limit"), "{\"calls_per_minute\": 5}"))
				.andExpect(status().isOk())
				.andExpect(jsonPath("$.calls_per_minute").value(5));
	}

	@Test
	void rateLimitErrors() throws Exception {
		mvc.perform(json(put("/agents/nobody/rate-limit"), "{\"calls_per_minute\": 5}")).andExpect(status().isNotFound());
		createAgent("reader", 30);
		mvc.perform(json(put("/agents/reader/rate-limit"), "{\"calls_per_minute\": 0}")).andExpect(status().isBadRequest());
		mvc.perform(json(put("/agents/reader/rate-limit"), "{}")).andExpect(status().isBadRequest());
	}

	// --- POST /agents/{name}/keys and DELETE /keys/{id} ---

	@Test
	void aNewKeyIsShownOnceAndOnlyItsHashIsStored() throws Exception {
		createAgent("reader", 30);
		MvcResult result = mvc.perform(withToken(post("/agents/reader/keys")))
				.andExpect(status().isCreated())
				.andExpect(jsonPath("$.id").value(1))
				.andExpect(jsonPath("$.agent").value("reader"))
				.andExpect(jsonPath("$.key", matchesPattern("^tg_[A-Za-z0-9_-]{43}$")))
				.andExpect(jsonPath("$.note").value(containsString("not shown again")))
				.andReturn();
		String key = JsonPath.read(result.getResponse().getContentAsString(), "$.key");

		String stored = jdbc.queryForObject("SELECT key_sha256 FROM admin.agent_keys WHERE id = 1", String.class);
		assertThat(stored).isEqualTo(KeyMaker.sha256Hex(key));

		// The list shows the key's id and state, never the key or its hash.
		mvc.perform(withToken(get("/agents")))
				.andExpect(jsonPath("$[0].keys[0].id").value(1))
				.andExpect(jsonPath("$[0].keys[0].active").value(true))
				.andExpect(jsonPath("$[0].keys[0].turned_off_at", nullValue()))
				.andExpect(content().string(not(containsString(key))))
				.andExpect(content().string(not(containsString(stored))));
	}

	@Test
	void keyForAnUnknownAgentGives404() throws Exception {
		mvc.perform(withToken(post("/agents/nobody/keys"))).andExpect(status().isNotFound());
		assertThat(jdbc.queryForObject("SELECT count(*) FROM admin.agent_keys", Integer.class)).isZero();
	}

	@Test
	void deleteTurnsTheKeyOffAndKeepsItsRow() throws Exception {
		createAgent("reader", 30);
		long id = createKey("reader");

		MvcResult first = mvc.perform(withToken(delete("/keys/" + id)))
				.andExpect(status().isOk())
				.andExpect(jsonPath("$.active").value(false))
				.andExpect(jsonPath("$.turned_off_at").isString())
				.andReturn();
		String turnedOffAt = JsonPath.read(first.getResponse().getContentAsString(), "$.turned_off_at");

		// Turning it off again changes nothing and keeps the first time.
		mvc.perform(withToken(delete("/keys/" + id)))
				.andExpect(status().isOk())
				.andExpect(jsonPath("$.turned_off_at").value(turnedOffAt));

		assertThat(jdbc.queryForObject("SELECT count(*) FROM admin.agent_keys", Integer.class)).isEqualTo(1);
		mvc.perform(withToken(get("/agents"))).andExpect(jsonPath("$[0].keys[0].active").value(false));
	}

	@Test
	void deleteErrors() throws Exception {
		mvc.perform(withToken(delete("/keys/99")))
				.andExpect(status().isNotFound())
				.andExpect(jsonPath("$.error").value("key 99 not found"));
		mvc.perform(withToken(delete("/keys/abc")))
				.andExpect(status().isBadRequest())
				.andExpect(jsonPath("$.error").value("id must be a whole number"));
	}

	// --- admin_log ---

	@Test
	void everyChangeIsLoggedAndFailedOnesAreNot() throws Exception {
		createAgent("reader", 30);
		mvc.perform(json(put("/agents/reader/tools"), "{\"tools\": [\"notes_*\"]}"));
		mvc.perform(json(put("/agents/reader/rate-limit"), "{\"calls_per_minute\": 10}"));
		long id = createKey("reader");
		mvc.perform(withToken(delete("/keys/" + id)));
		mvc.perform(withToken(delete("/keys/" + id)));

		// Failed changes:
		mvc.perform(json(post("/agents"), "{\"name\": \"reader\", \"calls_per_minute\": 10}"));
		mvc.perform(json(put("/agents/nobody/tools"), "{\"tools\": []}"));
		mvc.perform(json(put("/agents/reader/rate-limit"), "{\"calls_per_minute\": 0}"));
		mvc.perform(withToken(get("/agents")));

		List<Map<String, Object>> rows = adminLog();
		assertThat(rows).extracting(row -> row.get("action")).containsExactly(
				"agent created", "tools set", "rate limit set", "key created", "key turned off");
		assertThat(rows).extracting(row -> row.get("agent")).containsOnly("reader");
		assertThat(rows.get(1).get("detail")).isEqualTo("tools: [] -> [notes_*]");
		assertThat(rows.get(2).get("detail")).isEqualTo("calls_per_minute: 30 -> 10");
		assertThat(rows.get(3).get("detail")).isEqualTo("key id " + id);
	}

	@Test
	void settingTheSameValueAgainChangesNothingAndIsNotLogged() throws Exception {
		createAgent("reader", 30);
		mvc.perform(json(put("/agents/reader/tools"), "{\"tools\": [\"notes_*\", \"sql_query\"]}"));
		// The same tools in another order, with a repeat, and the same limit.
		mvc.perform(json(put("/agents/reader/tools"), "{\"tools\": [\"sql_query\", \"notes_*\", \"notes_*\"]}"))
				.andExpect(status().isOk());
		mvc.perform(json(put("/agents/reader/rate-limit"), "{\"calls_per_minute\": 30}"))
				.andExpect(status().isOk());

		assertThat(adminLog()).extracting(row -> row.get("action")).containsExactly("agent created", "tools set");
	}

	@Test
	void theKeyNeverReachesTheLog() throws Exception {
		createAgent("reader", 30);
		MvcResult result = mvc.perform(withToken(post("/agents/reader/keys"))).andReturn();
		String key = JsonPath.read(result.getResponse().getContentAsString(), "$.key");
		String everything = jdbc.queryForObject("SELECT string_agg(action || agent || detail, ' ') FROM admin.admin_log", String.class);
		assertThat(everything).doesNotContain(key).doesNotContain(KeyMaker.sha256Hex(key));
	}
}
