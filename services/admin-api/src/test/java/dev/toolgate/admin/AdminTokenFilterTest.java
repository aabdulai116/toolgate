package dev.toolgate.admin;

import static org.assertj.core.api.Assertions.assertThatCode;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import org.junit.jupiter.api.Test;

class AdminTokenFilterTest {

	@Test
	void refusesToStartWithoutAToken() {
		assertThatThrownBy(() -> new AdminTokenFilter(""))
				.isInstanceOf(IllegalStateException.class)
				.hasMessageContaining("ADMIN_TOKEN must be set to at least 32 characters");
		assertThatThrownBy(() -> new AdminTokenFilter(null)).isInstanceOf(IllegalStateException.class);
	}

	@Test
	void refusesAShortToken() {
		assertThatThrownBy(() -> new AdminTokenFilter("a".repeat(31))).isInstanceOf(IllegalStateException.class);
		assertThatCode(() -> new AdminTokenFilter("a".repeat(32))).doesNotThrowAnyException();
	}
}
