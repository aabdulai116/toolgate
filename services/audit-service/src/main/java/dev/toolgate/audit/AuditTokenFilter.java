package dev.toolgate.audit;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

/**
 * Every request on the API port needs "Authorization: Bearer <AUDIT_TOKEN>".
 * The same design as admin-api's AdminTokenFilter, with its own token, so a
 * security reviewer can read the log without being able to change agents.
 * Health checks and Prometheus use the separate management port.
 */
@Component
public class AuditTokenFilter extends OncePerRequestFilter {

	static final int MIN_TOKEN_LENGTH = 32;
	private static final String BEARER = "Bearer ";

	private final byte[] tokenHash;

	public AuditTokenFilter(@Value("${toolgate.audit-token}") String auditToken) {
		// Refuse to start rather than run with no token or a guessable one.
		if (auditToken == null || auditToken.length() < MIN_TOKEN_LENGTH) {
			throw new IllegalStateException("AUDIT_TOKEN must be set to at least " + MIN_TOKEN_LENGTH + " characters (see .env.example)");
		}
		this.tokenHash = sha256(auditToken);
	}

	@Override
	protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
			throws ServletException, IOException {
		String header = request.getHeader("Authorization");
		if (header != null && header.startsWith(BEARER)) {
			String given = header.substring(BEARER.length());
			// Comparing hashes with isEqual takes the same time however much of
			// the token is right, so timing can't reveal it bit by bit.
			if (MessageDigest.isEqual(sha256(given), tokenHash)) {
				chain.doFilter(request, response);
				return;
			}
		}
		response.setStatus(HttpServletResponse.SC_UNAUTHORIZED);
		response.setHeader("WWW-Authenticate", "Bearer");
		response.setContentType("application/json");
		response.setCharacterEncoding("UTF-8");
		response.getWriter().write("{\"error\":\"missing or wrong audit token: send 'Authorization: Bearer <AUDIT_TOKEN>'\"}");
	}

	private static byte[] sha256(String text) {
		try {
			return MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8));
		}
		catch (NoSuchAlgorithmException error) {
			// Every Java runtime must have SHA-256.
			throw new IllegalStateException(error);
		}
	}
}
