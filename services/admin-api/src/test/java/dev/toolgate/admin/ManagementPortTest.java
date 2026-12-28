package dev.toolgate.admin;

import static org.assertj.core.api.Assertions.assertThat;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;

import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalManagementPort;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.context.annotation.Import;

/**
 * Health and the Prometheus numbers are on the management port, with no
 * token, and the admin port serves no /actuator addresses at all. Real HTTP
 * on both ports, because MockMvc only reaches the main one.
 */
@SpringBootTest(
		webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT,
		properties = {"toolgate.admin-token=" + AgentApiTest.TOKEN, "management.server.port=0"})
@Import(TestDatabase.class)
class ManagementPortTest {

	@LocalServerPort
	private int port;

	@LocalManagementPort
	private int managementPort;

	private static HttpResponse<String> get(int onPort, String path, String token) throws Exception {
		HttpRequest.Builder request = HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + onPort + path)).GET();
		if (token != null) {
			request.header("Authorization", "Bearer " + token);
		}
		return HttpClient.newHttpClient().send(request.build(), HttpResponse.BodyHandlers.ofString());
	}

	@Test
	void healthAndProbesNeedNoTokenAndSayOnlyUp() throws Exception {
		// Docker Compose calls the first; Kubernetes calls the two probes.
		for (String path : new String[] {"/actuator/health", "/actuator/health/liveness", "/actuator/health/readiness"}) {
			HttpResponse<String> response = get(managementPort, path, null);
			assertThat(response.statusCode()).as(path).isEqualTo(200);
			assertThat(response.body()).as(path).contains("\"status\":\"UP\"").doesNotContain("components");
		}
	}

	@Test
	void prometheusNeedsNoTokenAndCountsAdminRequests() throws Exception {
		get(port, "/agents", AgentApiTest.TOKEN);
		HttpResponse<String> response = get(managementPort, "/actuator/prometheus", null);
		assertThat(response.statusCode()).isEqualTo(200);
		assertThat(response.body()).contains("jvm_memory_used_bytes").contains("uri=\"/agents\"");
	}

	@Test
	void theAdminPortServesNoActuatorAddresses() throws Exception {
		// Without the token every address is refused, so nothing is learned.
		assertThat(get(port, "/actuator/health", null).statusCode()).isEqualTo(401);
		assertThat(get(port, "/actuator/prometheus", null).statusCode()).isEqualTo(401);
		// With it, they don't exist.
		assertThat(get(port, "/actuator/health", AgentApiTest.TOKEN).statusCode()).isEqualTo(404);
		assertThat(get(port, "/actuator/prometheus", AgentApiTest.TOKEN).statusCode()).isEqualTo(404);
	}

	@Test
	void otherActuatorEndpointsAreNotExposed() throws Exception {
		for (String path : new String[] {"/actuator/env", "/actuator/beans", "/actuator/metrics", "/actuator/health/db"}) {
			assertThat(get(managementPort, path, null).statusCode()).as(path).isEqualTo(404);
		}
	}
}
