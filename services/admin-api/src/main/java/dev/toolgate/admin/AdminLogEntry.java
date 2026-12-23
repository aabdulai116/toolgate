package dev.toolgate.admin;

import java.time.Instant;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Table;

/** One row of admin_log: a change made through the API. */
@Entity
@Table(name = "admin_log")
public class AdminLogEntry {

	@Id
	@GeneratedValue(strategy = GenerationType.IDENTITY)
	private Long id;

	@Column(nullable = false, updatable = false)
	private Instant time;

	@Column(nullable = false, updatable = false)
	private String action;

	@Column(nullable = false, updatable = false)
	private String agent;

	@Column(nullable = false, updatable = false)
	private String detail;

	protected AdminLogEntry() {
	}

	public AdminLogEntry(Instant time, String action, String agent, String detail) {
		this.time = time;
		this.action = action;
		this.agent = agent;
		this.detail = detail;
	}

	public Long getId() {
		return id;
	}

	public Instant getTime() {
		return time;
	}

	public String getAction() {
		return action;
	}

	public String getAgent() {
		return agent;
	}

	public String getDetail() {
		return detail;
	}
}
