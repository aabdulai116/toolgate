package dev.toolgate.admin;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Set;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

/**
 * Every request needs "Authorization: Bearer <ADMIN_TOKEN>", except the
 * health checks, which Docker and Kubernetes call without a token.
 */
@Component
public class AdminTokenFilter extends OncePerRequestFilter {

	static final int MIN_TOKEN_LENGTH = 32;
	// The overall check (Docker Compose) and the two Kubernetes probes. Each
	// answers only "UP" or "DOWN".
	static final Set<String> HEALTH_PATHS = Set.of(
			"/actuator/health",
			"/actuator/health/liveness",
			"/actuator/health/readiness");
	private static final String BEARER = "Bearer ";

	private final byte[] tokenHash;

	public AdminTokenFilter(@Value("${toolgate.admin-token}") String adminToken) {
		// Refuse to start rather than run with no token or a guessable one.
		if (adminToken == null || adminToken.length() < MIN_TOKEN_LENGTH) {
			throw new IllegalStateException("ADMIN_TOKEN must be set to at least " + MIN_TOKEN_LENGTH + " characters (see .env.example)");
		}
		this.tokenHash = sha256(adminToken);
	}

	@Override
	protected boolean shouldNotFilter(HttpServletRequest request) {
		// Exact match on the path as sent. A looser test, like startsWith,
		// would let "/actuator/health/../../agents" through without a token.
		return HEALTH_PATHS.contains(request.getRequestURI()) && "GET".equals(request.getMethod());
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
		response.getWriter().write("{\"error\":\"missing or wrong admin token: send 'Authorization: Bearer <ADMIN_TOKEN>'\"}");
	}

	private static byte[] sha256(String text) {
		return KeyMaker.sha256Hex(text).getBytes(StandardCharsets.US_ASCII);
	}
}
