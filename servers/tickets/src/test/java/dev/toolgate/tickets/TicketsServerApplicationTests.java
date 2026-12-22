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
import org.springframework.boot.test.web.server.LocalServerPort;

/** Starts the real server on a free port and talks to it over HTTP with the MCP Java SDK's client. */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
class TicketsServerApplicationTests {

    @LocalServerPort
    private int port;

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

    private HttpResponse<String> get(String path) throws Exception {
        HttpRequest request = HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + port + path)).GET().build();
        return HttpClient.newHttpClient().send(request, HttpResponse.BodyHandlers.ofString());
    }

    @Test
    void healthSaysUpWithoutDetails() throws Exception {
        HttpResponse<String> response = get("/actuator/health");
        assertEquals(200, response.statusCode());
        assertTrue(response.body().contains("\"status\":\"UP\""), response.body());
        // No details about disk, database or other parts of the service.
        assertFalse(response.body().contains("components"), response.body());
    }

    @Test
    void otherActuatorEndpointsAreNotExposed() throws Exception {
        assertEquals(404, get("/actuator/env").statusCode());
        assertEquals(404, get("/actuator/beans").statusCode());
    }
}
