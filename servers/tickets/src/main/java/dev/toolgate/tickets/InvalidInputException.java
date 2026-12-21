package dev.toolgate.tickets;

/** Bad input from the caller. Its message is safe to show to the agent. */
public class InvalidInputException extends RuntimeException {

    public InvalidInputException(String message) {
        super(message);
    }
}
