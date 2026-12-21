package dev.toolgate.tickets;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

import org.junit.jupiter.api.Test;

class TicketStoreTest {

    private final TicketStore store = new TicketStore();

    private static List<String> ids(List<TicketMatch> matches) {
        List<String> ids = new ArrayList<>();
        for (TicketMatch match : matches) {
            ids.add(match.id());
        }
        return ids;
    }

    @Test
    void loadsThirtySampleTicketsWithFilledInFields() {
        assertEquals(30, store.size());
        Set<String> seen = new HashSet<>();
        for (int number = 1001; number <= 1030; number++) {
            Ticket ticket = store.get("T-" + number);
            assertTrue(seen.add(ticket.id()));
            assertTrue(!ticket.title().isBlank() && !ticket.description().isBlank());
            assertTrue(Set.of("open", "in_progress", "closed").contains(ticket.status()), ticket.status());
            assertTrue(Set.of("low", "medium", "high").contains(ticket.priority()), ticket.priority());
        }
    }

    @Test
    void searchFindsTheRightTickets() {
        assertEquals(List.of("T-1001", "T-1030"), ids(store.search("vpn")));
    }

    @Test
    void searchIgnoresCaseAndOuterSpaces() {
        assertEquals(ids(store.search("vpn")), ids(store.search("  VPN ")));
    }

    @Test
    void searchLooksInDescriptionsToo() {
        // "OOMKilled" is only in the description of T-1024, not its title.
        assertEquals(List.of("T-1024"), ids(store.search("oomkilled")));
    }

    @Test
    void searchWithNoMatchesReturnsAnEmptyList() {
        assertEquals(List.of(), store.search("no such words anywhere"));
    }

    @Test
    void searchRefusesEmptyAndOverlongQueries() {
        assertThrows(InvalidInputException.class, () -> store.search(""));
        assertThrows(InvalidInputException.class, () -> store.search("   "));
        assertThrows(InvalidInputException.class, () -> store.search(null));
        assertThrows(InvalidInputException.class, () -> store.search("x".repeat(201)));
        store.search("x".repeat(200));
    }

    @Test
    void getReturnsOneTicket() {
        Ticket ticket = store.get("T-1001");
        assertEquals("VPN drops every few minutes", ticket.title());
        assertEquals("Priya Shah", ticket.requester());
    }

    @Test
    void getAcceptsLowercaseIdsAndOuterSpaces() {
        assertEquals("T-1007", store.get("  t-1007 ").id());
    }

    @Test
    void unknownIdGivesAClearError() {
        InvalidInputException error = assertThrows(InvalidInputException.class, () -> store.get("T-9999"));
        assertEquals("no ticket with id 'T-9999'", error.getMessage());
    }

    @Test
    void getRefusesEmptyAndOverlongIds() {
        assertThrows(InvalidInputException.class, () -> store.get(""));
        assertThrows(InvalidInputException.class, () -> store.get(null));
        assertThrows(InvalidInputException.class, () -> store.get("T-" + "1".repeat(30)));
    }

    @Test
    void duplicateIdsInTheDataAreRefused() {
        Ticket ticket = new Ticket("T-1", "t", "open", "low", "r", "2026-01-01", "d");
        assertThrows(IllegalStateException.class, () -> new TicketStore(List.of(ticket, ticket)));
    }
}
