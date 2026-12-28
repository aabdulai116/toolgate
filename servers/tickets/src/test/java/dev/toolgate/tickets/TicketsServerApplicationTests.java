package dev.toolgate.tickets;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import io.modelcontextprotocol.modern.McpSchema.CallToolResult;
import io.modelcontextprotocol.modern.McpSchema.TextContent;
import io.modelcontextprotocol.modern.McpSchema.Tool;
import io.modelcontextprotocol.modern.client.McpClient;
import io.modelcontextprotocol.modern.client.McpSyncClient;
import io.modelcontextprotocol.modern.client.transport.HttpClientMcpTransport;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalManagementPort;
import org.springframework.boot.test.web.server.LocalServerPort;

/** Starts the real server on a free port and talks to it over HTTP with the MCP Java SDK's client. */
// A free management port too, so the test can run while a real tickets-server
// is using 9003.
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT, properties = "management.server.port=0")
class TicketsServerApplicationTests {

    @LocalServerPort
    private int port;

    @LocalManagementPort
    private int managementPort;

    private McpSyncClient client;

    @BeforeEach
    void connect() {
        HttpClientMcpTransport transport = HttpClientMcpTransport.builder("http://127.0.0.1:" + port + "/mcp").build();
        client = McpClient.sync(transport).build();
    }

    private static String text(CallToolResult result) {
        TextContent content = (TextContent) result.content().get(0);
        return content.text();
    }

    @Test
    void listsBothToolsWithDescriptions() {
        List<String> names = new ArrayList<>();
        for (Tool tool : client.listTools().list().tools()) {
            names.add(tool.name());
            assertFalse(tool.description().isBlank());
        }
        names.sort(null);
        assertEquals(List.of("get", "search"), names);
    }

    @Test
    void everyToolSaysItOnlyReads() {
        // Without these hints MCP clients must assume a tool may destroy data
        // or reach the outside world, and may ask a person before every call.
        for (Tool tool : client.listTools().list().tools()) {
            assertTrue(tool.annotations() != null, tool.name());
            assertEquals(Boolean.TRUE, tool.annotations().readOnlyHint(), tool.name());
            assertEquals(Boolean.FALSE, tool.annotations().destructiveHint(), tool.name());
            assertEquals(Boolean.FALSE, tool.annotations().openWorldHint(), tool.name());
        }
    }

    @Test
    void searchOverMcp() {
        CallToolResult result = client.tool("search").arguments(Map.of("query", "printer")).call();
        assertFalse(Boolean.TRUE.equals(result.isError()));
        assertTrue(text(result).contains("T-1004"), text(result));
        Map<?, ?> structured = (Map<?, ?>) result.structuredContent();
        assertEquals(1, ((List<?>) structured.get("matches")).size());
    }

    @Test
    void getOverMcp() {
        CallToolResult result = client.tool("get").arguments(Map.of("id", "T-1010")).call();
        assertFalse(Boolean.TRUE.equals(result.isError()));
        Map<?, ?> structured = (Map<?, ?>) result.structuredContent();
        assertEquals("Two factor codes not arriving", structured.get("title"));
    }

    @Test
    void unknownIdIsAnErrorResultNotACrash() {
        CallToolResult result = client.tool("get").arguments(Map.of("id", "T-9999")).call();
        assertTrue(Boolean.TRUE.equals(result.isError()));
        assertTrue(text(result).contains("no ticket with id 'T-9999'"), text(result));
    }

    @Test
    void emptyQueryIsAnErrorResult() {
        CallToolResult result = client.tool("search").arguments(Map.of("query", " ")).call();
        assertTrue(Boolean.TRUE.equals(result.isError()));
        assertTrue(text(result).contains("query must not be empty"), text(result));
    }

    @Test
    void missingArgumentIsAnErrorResult() {
        CallToolResult result = client.tool("search").arguments(Map.of()).call();
        assertTrue(Boolean.TRUE.equals(result.isError()));
    }

    private HttpResponse<String> get(int onPort, String path) throws Exception {
        HttpRequest request = HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + onPort + path)).GET().build();
        return HttpClient.newHttpClient().send(request, HttpResponse.BodyHandlers.ofString());
    }

    @Test
    void healthSaysUpWithoutDetails() throws Exception {
        HttpResponse<String> response = get(managementPort, "/actuator/health");
        assertEquals(200, response.statusCode());
        assertTrue(response.body().contains("\"status\":\"UP\""), response.body());
        // No details about disk, database or other parts of the service.
        assertFalse(response.body().contains("components"), response.body());
    }

    @Test
    void prometheusCountsMcpRequests() throws Exception {
        client.tool("search").arguments(Map.of("query", "printer")).call();
        HttpResponse<String> response = get(managementPort, "/actuator/prometheus");
        assertEquals(200, response.statusCode());
        assertTrue(response.body().contains("jvm_memory_used_bytes"), "no JVM metrics");
        assertTrue(response.body().contains("http_server_requests_seconds_count{"), "no HTTP request metrics");
        assertTrue(response.body().contains("uri=\"/mcp\""), "MCP requests not counted");
    }

    @Test
    void theMcpPortServesNoActuatorEndpoints() throws Exception {
        // The gateway and anything else that can reach the MCP port can't
        // read the service's numbers or health.
        assertEquals(404, get(port, "/actuator/health").statusCode());
        assertEquals(404, get(port, "/actuator/prometheus").statusCode());
    }

    @Test
    void otherActuatorEndpointsAreNotExposed() throws Exception {
        assertEquals(404, get(managementPort, "/actuator/env").statusCode());
        assertEquals(404, get(managementPort, "/actuator/beans").statusCode());
        assertEquals(404, get(managementPort, "/actuator/metrics").statusCode());
    }
}
