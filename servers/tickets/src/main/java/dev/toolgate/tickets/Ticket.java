package dev.toolgate.tickets;

/** One help desk ticket. A record only holds data; Java writes the constructor and getters. */
public record Ticket(
        String id,
        String title,
        String status,
        String priority,
        String requester,
        String createdOn,
        String description) {
}
