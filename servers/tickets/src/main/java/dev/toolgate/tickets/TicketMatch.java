package dev.toolgate.tickets;

/** What search returns for each matching ticket: enough to pick one, then call get. */
public record TicketMatch(String id, String title, String status, String priority) {

    static TicketMatch of(Ticket ticket) {
        return new TicketMatch(ticket.id(), ticket.title(), ticket.status(), ticket.priority());
    }
}
