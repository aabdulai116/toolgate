package dev.toolgate.admin;

import java.time.Instant;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.FetchType;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.JoinColumn;
import jakarta.persistence.ManyToOne;
import jakarta.persistence.Table;

/** One key of an agent. Only its SHA-256 hash is stored. */
@Entity
@Table(name = "agent_keys")
public class AgentKey {

	@Id
	@GeneratedValue(strategy = GenerationType.IDENTITY)
	private Long id;

	@ManyToOne(fetch = FetchType.LAZY, optional = false)
	@JoinColumn(name = "agent_id", nullable = false, updatable = false)
	private Agent agent;

	@Column(name = "key_sha256", nullable = false, unique = true, updatable = false)
	private String keySha256;

	@Column(name = "created_at", nullable = false, updatable = false)
	private Instant createdAt;

	@Column(name = "turned_off_at")
	private Instant turnedOffAt;

	protected AgentKey() {
	}

	public AgentKey(Agent agent, String keySha256, Instant createdAt) {
		this.agent = agent;
		this.keySha256 = keySha256;
		this.createdAt = createdAt;
	}

	public Long getId() {
		return id;
	}

	public Agent getAgent() {
		return agent;
	}

	public String getKeySha256() {
		return keySha256;
	}

	public Instant getCreatedAt() {
		return createdAt;
	}

	public Instant getTurnedOffAt() {
		return turnedOffAt;
	}

	public boolean isActive() {
		return turnedOffAt == null;
	}

	public void turnOff(Instant when) {
		this.turnedOffAt = when;
	}
}
