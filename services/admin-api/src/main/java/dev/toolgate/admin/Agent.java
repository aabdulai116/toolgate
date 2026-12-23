package dev.toolgate.admin;

import java.time.Instant;
import java.util.ArrayList;
import java.util.Collection;
import java.util.List;
import java.util.SortedSet;
import java.util.TreeSet;

import jakarta.persistence.CollectionTable;
import jakarta.persistence.Column;
import jakarta.persistence.ElementCollection;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.JoinColumn;
import jakarta.persistence.OneToMany;
import jakarta.persistence.OrderBy;
import jakarta.persistence.Table;
import org.hibernate.annotations.SortNatural;

/** One agent: its name, its rate limit, the tools it may use and its keys. */
@Entity
@Table(name = "agents")
public class Agent {

	@Id
	@GeneratedValue(strategy = GenerationType.IDENTITY)
	private Long id;

	@Column(nullable = false, unique = true, updatable = false)
	private String name;

	@Column(name = "calls_per_minute", nullable = false)
	private int callsPerMinute;

	@Column(name = "created_at", nullable = false, updatable = false)
	private Instant createdAt;

	@ElementCollection
	@CollectionTable(name = "agent_tools", joinColumns = @JoinColumn(name = "agent_id"))
	@Column(name = "pattern", nullable = false)
	@SortNatural
	private SortedSet<String> tools = new TreeSet<>();

	@OneToMany(mappedBy = "agent")
	@OrderBy("id")
	private List<AgentKey> keys = new ArrayList<>();

	// JPA needs a no-argument constructor to load rows.
	protected Agent() {
	}

	public Agent(String name, int callsPerMinute, Instant createdAt) {
		this.name = name;
		this.callsPerMinute = callsPerMinute;
		this.createdAt = createdAt;
	}

	public Long getId() {
		return id;
	}

	public String getName() {
		return name;
	}

	public int getCallsPerMinute() {
		return callsPerMinute;
	}

	public void setCallsPerMinute(int callsPerMinute) {
		this.callsPerMinute = callsPerMinute;
	}

	public Instant getCreatedAt() {
		return createdAt;
	}

	public SortedSet<String> getTools() {
		return tools;
	}

	public void replaceTools(Collection<String> newTools) {
		tools.clear();
		tools.addAll(newTools);
	}

	public List<AgentKey> getKeys() {
		return keys;
	}
}
