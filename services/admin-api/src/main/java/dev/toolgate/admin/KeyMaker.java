package dev.toolgate.admin;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.security.SecureRandom;
import java.util.Base64;
import java.util.HexFormat;

import org.springframework.stereotype.Component;

/**
 * Makes agent keys in the same format as gateway/make_key.py, and hashes them
 * the same way the gateway does, so the gateway can check keys made here.
 */
@Component
public class KeyMaker {

	private static final int KEY_BYTES = 32;

	private final SecureRandom random = new SecureRandom();

	public String newKey() {
		byte[] bytes = new byte[KEY_BYTES];
		random.nextBytes(bytes);
		// URL-safe base64 without padding is what Python's secrets.token_urlsafe gives.
		String encoded = Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
		return "tg_" + encoded;
	}

	public static String sha256Hex(String text) {
		MessageDigest digest;
		try {
			digest = MessageDigest.getInstance("SHA-256");
		}
		catch (NoSuchAlgorithmException error) {
			// Every Java runtime must provide SHA-256, so this can't happen.
			throw new IllegalStateException(error);
		}
		byte[] hash = digest.digest(text.getBytes(StandardCharsets.UTF_8));
		return HexFormat.of().formatHex(hash);
	}
}
