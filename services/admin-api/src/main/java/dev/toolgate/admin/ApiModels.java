package dev.toolgate.admin;

import java.time.Instant;
import java.util.ArrayList;
import java.util.List;

import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;

/** The JSON that comes in and goes out. Field names are sent in snake_case. */
public final class ApiModels {

	// The same rules as the CHECKs in V1__create_agent_tables.sql.
	static final String NAME_RULE = "^[a-z][a-z0-9-]{0,63}$";
	static final String TOOL_RULE = "^[A-Za-z0-9_.*?-]{1,100}$";
	static final int MAX_CALLS_PER_MINUTE = 100_000;
	static final int MAX_TOOLS = 100;

	private ApiModels() {
	}

	public record CreateAgentRequest(
			@NotNull(message = "is required")
			@Pattern(regexp = NAME_RULE, message = "must start with a lowercase letter, use only lowercase letters, digits and hyphens, and be at most 64 characters")
			String name,

			@NotNull(message = "is required")
			@Min(value = 1, message = "must be at least 1")
			@Max(value = MAX_CALLS_PER_MINUTE, message = "must be at most 100000")
			Integer callsPerMinute) {
	}

	public record ToolsRequest(
			@NotNull(message = "is required")
			@Size(max = MAX_TOOLS, message = "may hold at most 100 patterns")
			List<
					@NotNull(message = "must not be null")
					@Pattern(regexp = TOOL_RULE, message = "must be 1 to 100 letters, digits, '_', '.', '-', '*' or '?'")
					String> tools) {
	}

	public record RateLimitRequest(
			@NotNull(message = "is required")
			@Min(value = 1, message = "must be at least 1")
			@Max(value = MAX_CALLS_PER_MINUTE, message = "must be at most 100000")
			Integer callsPerMinute) {
	}

	/** An agent as the API shows it. Key hashes are left out; they aren't needed to manage keys. */
	public record AgentView(String name, int callsPerMinute, List<String> tools, List<KeyView> keys, Instant createdAt) {

		static AgentView of(Agent agent) {
			List<KeyView> keyViews = new ArrayList<>();
			for (AgentKey key : agent.getKeys()) {
				keyViews.add(KeyView.of(key));
			}
			List<String> tools = new ArrayList<>(agent.getTools());
			return new AgentView(agent.getName(), agent.getCallsPerMinute(), tools, keyViews, agent.getCreatedAt());
		}
	}

	public record KeyView(long id, String agent, boolean active, Instant createdAt, Instant turnedOffAt) {

		static KeyView of(AgentKey key) {
			return new KeyView(key.getId(), key.getAgent().getName(), key.isActive(), key.getCreatedAt(), key.getTurnedOffAt());
		}
	}

	/** The only answer that ever holds a key. */
	public record NewKeyView(long id, String agent, String key, Instant createdAt, String note) {
	}

	public record ErrorView(String error) {
	}
}
