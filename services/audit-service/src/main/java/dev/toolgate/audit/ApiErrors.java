package dev.toolgate.audit;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.dao.DataAccessException;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.HttpRequestMethodNotSupportedException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;

import dev.toolgate.audit.AuditController.BadRequestException;

/** Turns errors into short JSON answers with the right status code. */
@RestControllerAdvice
public class ApiErrors {

	private static final Logger logger = LoggerFactory.getLogger(ApiErrors.class);

	public record ErrorView(String error) {
	}

	@ExceptionHandler(BadRequestException.class)
	ResponseEntity<ErrorView> badRequest(BadRequestException error) {
		return answer(HttpStatus.BAD_REQUEST, error.getMessage());
	}

	// Most often Postgres being down or restarting. Logged in full, so a real
	// bug still shows in the logs, but the caller only learns to try again.
	@ExceptionHandler(DataAccessException.class)
	ResponseEntity<ErrorView> databaseUnavailable(DataAccessException error) {
		logger.error("database error", error);
		return answer(HttpStatus.SERVICE_UNAVAILABLE, "the database is unavailable right now; try again shortly");
	}

	@ExceptionHandler(HttpRequestMethodNotSupportedException.class)
	ResponseEntity<ErrorView> wrongMethod(HttpRequestMethodNotSupportedException error) {
		return answer(HttpStatus.METHOD_NOT_ALLOWED, error.getMethod() + " is not allowed here");
	}

	private static ResponseEntity<ErrorView> answer(HttpStatus status, String message) {
		return ResponseEntity.status(status).body(new ErrorView(message));
	}
}
