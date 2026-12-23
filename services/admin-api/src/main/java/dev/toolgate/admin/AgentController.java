package dev.toolgate.admin;

import java.util.List;

import jakarta.validation.Valid;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

import dev.toolgate.admin.ApiModels.AgentView;
import dev.toolgate.admin.ApiModels.CreateAgentRequest;
import dev.toolgate.admin.ApiModels.KeyView;
import dev.toolgate.admin.ApiModels.NewKeyView;
import dev.toolgate.admin.ApiModels.RateLimitRequest;
import dev.toolgate.admin.ApiModels.ToolsRequest;

@RestController
public class AgentController {

	private final AgentService service;

	public AgentController(AgentService service) {
		this.service = service;
	}

	@PostMapping("/agents")
	@ResponseStatus(HttpStatus.CREATED)
	public AgentView createAgent(@Valid @RequestBody CreateAgentRequest request) {
		return service.createAgent(request.name(), request.callsPerMinute());
	}

	@GetMapping("/agents")
	public List<AgentView> listAgents() {
		return service.listAgents();
	}

	@PutMapping("/agents/{name}/tools")
	public AgentView setTools(@PathVariable String name, @Valid @RequestBody ToolsRequest request) {
		return service.setTools(name, request.tools());
	}

	@PutMapping("/agents/{name}/rate-limit")
	public AgentView setRateLimit(@PathVariable String name, @Valid @RequestBody RateLimitRequest request) {
		return service.setRateLimit(name, request.callsPerMinute());
	}

	@PostMapping("/agents/{name}/keys")
	@ResponseStatus(HttpStatus.CREATED)
	public NewKeyView createKey(@PathVariable String name) {
		return service.createKey(name);
	}

	// DELETE turns the key off rather than erasing it, so the record of the
	// key and when it stopped working stays in the database.
	@DeleteMapping("/keys/{id}")
	public KeyView turnOffKey(@PathVariable long id) {
		return service.turnOffKey(id);
	}
}
