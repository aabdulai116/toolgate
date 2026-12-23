package dev.toolgate.admin;

import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.List;
import java.util.TreeSet;

import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import dev.toolgate.admin.ApiErrors.ConflictException;
import dev.toolgate.admin.ApiErrors.NotFoundException;
import dev.toolgate.admin.ApiModels.AgentView;
import dev.toolgate.admin.ApiModels.KeyView;
import dev.toolgate.admin.ApiModels.NewKeyView;

/**
 * Every change and its admin_log row happen in one transaction, so a change
 * is never saved without its log row, or the other way round.
 */
@Service
public class AgentService {

	private final AgentRepository agents;
	private final AgentKeyRepository keys;
	private final AdminLogRepository adminLog;
	private final KeyMaker keyMaker;

	public AgentService(AgentRepository agents, AgentKeyRepository keys, AdminLogRepository adminLog, KeyMaker keyMaker) {
		this.agents = agents;
		this.keys = keys;
		this.adminLog = adminLog;
		this.keyMaker = keyMaker;
	}

	@Transactional
	public AgentView createAgent(String name, int callsPerMinute) {
		if (agents.existsByName(name)) {
			throw new ConflictException("agent '" + name + "' already exists");
		}
		Agent agent = new Agent(name, callsPerMinute, now());
		// saveAndFlush, not save, so a name taken by a request running at the
		// same moment fails here, inside this method, not later at commit.
		agents.saveAndFlush(agent);
		record("agent created", name, "calls_per_minute=" + callsPerMinute);
		return AgentView.of(agent);
	}

	@Transactional(readOnly = true)
	public List<AgentView> listAgents() {
		List<AgentView> views = new ArrayList<>();
		for (Agent agent : agents.findAllByOrderByNameAsc()) {
			views.add(AgentView.of(agent));
		}
		return views;
	}

	@Transactional
	public AgentView setTools(String name, List<String> tools) {
		Agent agent = findAgent(name);
		// A set drops repeated patterns and keeps them sorted.
		TreeSet<String> newTools = new TreeSet<>(tools);
		// Setting the same tools again is not a change, so it isn't logged.
		if (newTools.equals(agent.getTools())) {
			return AgentView.of(agent);
		}
		String before = String.join(",", agent.getTools());
		agent.replaceTools(newTools);
		String after = String.join(",", newTools);
		record("tools set", name, "tools: [" + before + "] -> [" + after + "]");
		return AgentView.of(agent);
	}

	@Transactional
	public AgentView setRateLimit(String name, int callsPerMinute) {
		Agent agent = findAgent(name);
		int before = agent.getCallsPerMinute();
		if (before == callsPerMinute) {
			return AgentView.of(agent);
		}
		agent.setCallsPerMinute(callsPerMinute);
		record("rate limit set", name, "calls_per_minute: " + before + " -> " + callsPerMinute);
		return AgentView.of(agent);
	}

	@Transactional
	public NewKeyView createKey(String name) {
		Agent agent = findAgent(name);
		String key = keyMaker.newKey();
		AgentKey saved = keys.saveAndFlush(new AgentKey(agent, KeyMaker.sha256Hex(key), now()));
		// The log names the key by its id. The key itself is never stored or logged.
		record("key created", name, "key id " + saved.getId());
		return new NewKeyView(saved.getId(), name, key, saved.getCreatedAt(),
				"Save this key now. It is not shown again; only its hash is stored.");
	}

	@Transactional
	public KeyView turnOffKey(long id) {
		AgentKey key = keys.findById(id).orElseThrow(() -> new NotFoundException("key " + id + " not found"));
		// Turning off a key that is already off changes nothing, so it isn't logged again.
		if (key.isActive()) {
			key.turnOff(now());
			record("key turned off", key.getAgent().getName(), "key id " + id);
		}
		return KeyView.of(key);
	}

	private Agent findAgent(String name) {
		return agents.findByName(name).orElseThrow(() -> new NotFoundException("agent '" + name + "' not found"));
	}

	private void record(String action, String agentName, String detail) {
		adminLog.save(new AdminLogEntry(now(), action, agentName, detail));
	}

	// Postgres keeps microseconds; cutting the rest here means the time we
	// send back is exactly the one stored.
	private static Instant now() {
		return Instant.now().truncatedTo(ChronoUnit.MICROS);
	}
}
