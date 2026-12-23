package dev.toolgate.admin;

import java.util.ArrayList;
import java.util.List;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.dao.DataAccessException;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.transaction.TransactionException;
import org.springframework.web.HttpMediaTypeNotSupportedException;
import org.springframework.web.HttpRequestMethodNotSupportedException;
import org.springframework.validation.FieldError;
import org.springframework.web.bind.MethodArgumentNotValidException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;
import org.springframework.web.method.annotation.MethodArgumentTypeMismatchException;

import dev.toolgate.admin.ApiModels.ErrorView;
import tools.jackson.core.exc.StreamConstraintsException;
import tools.jackson.databind.exc.UnrecognizedPropertyException;

/** Turns errors into short JSON answers with the right status code. */
@RestControllerAdvice
public class ApiErrors {

	private static final Logger logger = LoggerFactory.getLogger(ApiErrors.class);

	public static class NotFoundException extends RuntimeException {
		public NotFoundException(String message) {
			super(message);
		}
	}

	public static class ConflictException extends RuntimeException {
		public ConflictException(String message) {
			super(message);
		}
	}

	@ExceptionHandler(NotFoundException.class)
	ResponseEntity<ErrorView> notFound(NotFoundException error) {
		return answer(HttpStatus.NOT_FOUND, error.getMessage());
	}

	@ExceptionHandler(ConflictException.class)
	ResponseEntity<ErrorView> conflict(ConflictException error) {
		return answer(HttpStatus.CONFLICT, error.getMessage());
	}

	// Two requests creating the same name at once both pass the "already
	// exists" check; the database's UNIQUE rule stops the second one here.
	@ExceptionHandler(DataIntegrityViolationException.class)
	ResponseEntity<ErrorView> databaseRefused(DataIntegrityViolationException error) {
		return answer(HttpStatus.CONFLICT, "the database refused the change because it conflicts with existing data, for example a name that is already taken");
	}

	// Any other database failure, most often Postgres being down or
	// restarting. Logged in full, so a real bug still shows in the logs, but
	// the caller only learns to try again.
	@ExceptionHandler({ DataAccessException.class, TransactionException.class })
	ResponseEntity<ErrorView> databaseUnavailable(RuntimeException error) {
		logger.error("database error", error);
		return answer(HttpStatus.SERVICE_UNAVAILABLE, "the database is unavailable right now; try again shortly");
	}

	@ExceptionHandler(MethodArgumentNotValidException.class)
	ResponseEntity<ErrorView> invalid(MethodArgumentNotValidException error) {
		List<String> problems = new ArrayList<>();
		for (FieldError fieldError : error.getBindingResult().getFieldErrors()) {
			problems.add(snakeCase(fieldError.getField()) + " " + fieldError.getDefaultMessage());
		}
		problems.sort(null);
		return answer(HttpStatus.BAD_REQUEST, String.join("; ", problems));
	}

	@ExceptionHandler(HttpMessageNotReadableException.class)
	ResponseEntity<ErrorView> unreadable(HttpMessageNotReadableException error) {
		Throwable cause = error.getMostSpecificCause();
		if (cause instanceof UnrecognizedPropertyException unknown) {
			return answer(HttpStatus.BAD_REQUEST, "unknown field '" + unknown.getPropertyName() + "'");
		}
		if (cause instanceof StreamConstraintsException) {
			return answer(HttpStatus.BAD_REQUEST, "the request body is too large");
		}
		return answer(HttpStatus.BAD_REQUEST, "the request body must be a JSON object with the right field types");
	}

	@ExceptionHandler(MethodArgumentTypeMismatchException.class)
	ResponseEntity<ErrorView> wrongType(MethodArgumentTypeMismatchException error) {
		return answer(HttpStatus.BAD_REQUEST, error.getName() + " must be a whole number");
	}

	@ExceptionHandler(HttpMediaTypeNotSupportedException.class)
	ResponseEntity<ErrorView> notJson(HttpMediaTypeNotSupportedException error) {
		return answer(HttpStatus.UNSUPPORTED_MEDIA_TYPE, "send the body as JSON, with Content-Type: application/json");
	}

	@ExceptionHandler(HttpRequestMethodNotSupportedException.class)
	ResponseEntity<ErrorView> wrongMethod(HttpRequestMethodNotSupportedException error) {
		return answer(HttpStatus.METHOD_NOT_ALLOWED, error.getMethod() + " is not allowed here");
	}

	private static ResponseEntity<ErrorView> answer(HttpStatus status, String message) {
		return ResponseEntity.status(status).body(new ErrorView(message));
	}

	// Validation reports Java names like callsPerMinute; the API's JSON says calls_per_minute.
	static String snakeCase(String javaName) {
		StringBuilder result = new StringBuilder();
		for (char letter : javaName.toCharArray()) {
			if (Character.isUpperCase(letter)) {
				result.append('_');
				result.append(Character.toLowerCase(letter));
			}
			else {
				result.append(letter);
			}
		}
		return result.toString();
	}
}
