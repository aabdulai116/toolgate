package dev.toolgate.tickets;

import java.io.IOException;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

import org.springframework.core.io.ClassPathResource;
import org.springframework.stereotype.Component;
import tools.jackson.databind.json.JsonMapper;

/**
 * Loads the sample tickets once at startup and answers searches from memory.
 * The tickets never change while the server runs, so there is nothing to lock.
 */
@Component
public class TicketStore {

    static final int MAX_QUERY_LENGTH = 200;
    static final int MAX_ID_LENGTH = 20;

    private final Map<String, Ticket> ticketsById;

    public TicketStore() {
        this(loadSampleTickets());
    }

    TicketStore(List<Ticket> tickets) {
        Map<String, Ticket> byId = new LinkedHashMap<>();
        for (Ticket ticket : tickets) {
            if (byId.containsKey(ticket.id())) {
                throw new IllegalStateException("ticket id used twice: " + ticket.id());
            }
            byId.put(ticket.id(), ticket);
        }
        this.ticketsById = byId;
    }

    private static List<Ticket> loadSampleTickets() {
        JsonMapper mapper = JsonMapper.builder().build();
        try (InputStream input = new ClassPathResource("tickets.json").getInputStream()) {
            Ticket[] tickets = mapper.readValue(input, Ticket[].class);
            return List.of(tickets);
        } catch (IOException error) {
            throw new IllegalStateException("could not read tickets.json", error);
        }
    }

    public int size() {
        return ticketsById.size();
    }

    /** Case-insensitive search over each ticket's title and description. */
    public List<TicketMatch> search(String query) {
        if (query == null || query.isBlank()) {
            throw new InvalidInputException("query must not be empty");
        }
        if (query.length() > MAX_QUERY_LENGTH) {
            throw new InvalidInputException("query must be at most " + MAX_QUERY_LENGTH + " characters");
        }
        // Locale.ROOT, so lowercasing works the same on every computer. In a
        // Turkish locale, for example, "I".toLowerCase() is not "i".
        String needle = query.strip().toLowerCase(Locale.ROOT);
        List<TicketMatch> matches = new ArrayList<>();
        for (Ticket ticket : ticketsById.values()) {
            String haystack = (ticket.title() + "\n" + ticket.description()).toLowerCase(Locale.ROOT);
            if (haystack.contains(needle)) {
                matches.add(TicketMatch.of(ticket));
            }
        }
        return matches;
    }

    /** The ticket with this id, for example "T-1001". */
    public Ticket get(String id) {
        if (id == null || id.isBlank()) {
            throw new InvalidInputException("id must not be empty");
        }
        if (id.length() > MAX_ID_LENGTH) {
            throw new InvalidInputException("id must be at most " + MAX_ID_LENGTH + " characters");
        }
        Ticket ticket = ticketsById.get(id.strip().toUpperCase(Locale.ROOT));
        if (ticket == null) {
            throw new InvalidInputException("no ticket with id '" + id.strip() + "'");
        }
        return ticket;
    }
}
