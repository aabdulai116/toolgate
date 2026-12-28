package dev.toolgate.admin;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalManagementPort;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.MockMvc;
import org.testcontainers.postgresql.PostgreSQLContainer;
import org.testcontainers.utility.DockerImageName;

/**
 * Stops Postgres under a running admin-api. This test has its own container,
 * because it stops it, and the other tests share theirs.
 */
@SpringBootTest(
		webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT,
		properties = {"toolgate.admin-token=" + AgentApiTest.TOKEN, "management.server.port=0"})
@AutoConfigureMockMvc
class DatabaseDownTest {

	static final PostgreSQLContainer POSTGRES =
			new PostgreSQLContainer(DockerImageName.parse(TestDatabase.IMAGE).asCompatibleSubstituteFor("postgres"));

	@DynamicPropertySource
	static void database(DynamicPropertyRegistry registry) {
		POSTGRES.start();
		registry.add("spring.datasource.url", POSTGRES::getJdbcUrl);
		registry.add("spring.datasource.username", POSTGRES::getUsername);
		registry.add("spring.datasource.password", POSTGRES::getPassword);
	}

	@Autowired
	private MockMvc mvc;

	@LocalManagementPort
	private int managementPort;

	@Test
	void aDownDatabaseGivesAQuick503AndHealthStaysUp() throws Exception {
		mvc.perform(get("/agents").header("Authorization", "Bearer " + AgentApiTest.TOKEN)).andExpect(status().isOk());

		POSTGRES.stop();

		// The first request may get a pooled connection that has just died;
		// the second has to wait for a new one. Both must answer quickly.
		for (int attempt = 0; attempt < 2; attempt++) {
			long started = System.nanoTime();
			mvc.perform(get("/agents").header("Authorization", "Bearer " + AgentApiTest.TOKEN))
					.andExpect(status().isServiceUnavailable())
					.andExpect(jsonPath("$.error").value("the database is unavailable right now; try again shortly"));
			double seconds = (System.nanoTime() - started) / 1e9;
			// Not the connection pool's default 30 second wait.
			assertThat(seconds).isLessThan(6.0);
		}

		// The health check says only that admin-api itself is running.
		// Restarting it can't bring Postgres back, so Postgres being down
		// must not make it fail.
		HttpRequest health = HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + managementPort + "/actuator/health")).build();
		HttpResponse<String> response = HttpClient.newHttpClient().send(health, HttpResponse.BodyHandlers.ofString());
		assertThat(response.statusCode()).isEqualTo(200);
		assertThat(response.body()).contains("\"status\":\"UP\"");
	}
}
