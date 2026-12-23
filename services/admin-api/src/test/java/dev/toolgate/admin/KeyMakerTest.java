package dev.toolgate.admin;

import static org.assertj.core.api.Assertions.assertThat;

import java.util.HashSet;
import java.util.Set;

import org.junit.jupiter.api.Test;

class KeyMakerTest {

	private final KeyMaker keyMaker = new KeyMaker();

	@Test
	void keysLookLikeTheGatewaysKeys() {
		String key = keyMaker.newKey();
		// "tg_" plus 32 random bytes in URL-safe base64 without padding (43 characters),
		// the same as Python's "tg_" + secrets.token_urlsafe(32).
		assertThat(key).matches("^tg_[A-Za-z0-9_-]{43}$");
	}

	@Test
	void keysAreDifferentEachTime() {
		Set<String> keys = new HashSet<>();
		for (int i = 0; i < 1000; i++) {
			keys.add(keyMaker.newKey());
		}
		assertThat(keys).hasSize(1000);
	}

	@Test
	void hashMatchesTheGatewaysHash() {
		// Worked out separately: printf 'tg_example' | shasum -a 256
		assertThat(KeyMaker.sha256Hex("tg_example"))
				.isEqualTo("849bcdf2697a91c638e19b84148f16dfc88df7d48e384922ea779360f0837bc4");
	}

	@Test
	void snakeCaseNamesInErrors() {
		assertThat(ApiErrors.snakeCase("callsPerMinute")).isEqualTo("calls_per_minute");
		assertThat(ApiErrors.snakeCase("tools[0]")).isEqualTo("tools[0]");
	}
}
