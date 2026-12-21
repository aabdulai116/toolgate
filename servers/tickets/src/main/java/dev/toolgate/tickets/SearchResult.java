package dev.toolgate.tickets;

import java.util.List;

/**
 * What search returns. MCP requires structured tool output to be a JSON
 * object, not a bare list, so the matches are wrapped in one.
 */
public record SearchResult(List<TicketMatch> matches) {
}
