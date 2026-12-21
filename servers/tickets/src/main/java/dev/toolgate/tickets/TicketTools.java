package dev.toolgate.tickets;

import org.springframework.ai.mcp.annotation.McpTool;
import org.springframework.ai.mcp.annotation.McpToolParam;
import org.springframework.stereotype.Component;

/** The two MCP tools. Spring AI finds the @McpTool methods when the server starts. */
@Component
public class TicketTools {

    private final TicketStore store;

    public TicketTools(TicketStore store) {
        this.store = store;
    }

    // Both tools only read. Without these hints MCP clients must assume a tool
    // may change or destroy data, and may ask a person before each call.
    @McpTool(name = "search", generateOutputSchema = true,
            annotations = @McpTool.McpAnnotations(readOnlyHint = true, destructiveHint = false, idempotentHint = true, openWorldHint = false),
            description = "Search the help desk tickets for a word or phrase (case insensitive). "
            + "Returns the id, title, status and priority of each matching ticket.")
    public SearchResult search(
            @McpToolParam(description = "Word or phrase to look for in ticket titles and descriptions") String query) {
        return new SearchResult(store.search(query));
    }

    @McpTool(name = "get", generateOutputSchema = true,
            annotations = @McpTool.McpAnnotations(readOnlyHint = true, destructiveHint = false, idempotentHint = true, openWorldHint = false),
            description = "Return one ticket in full, by the id that search returns, for example T-1001.")
    public Ticket get(@McpToolParam(description = "Ticket id, for example T-1001") String id) {
        return store.get(id);
    }
}
