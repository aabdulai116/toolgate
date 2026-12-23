package dev.toolgate.admin;

import java.util.List;
import java.util.Optional;

import org.springframework.data.jpa.repository.JpaRepository;

public interface AgentRepository extends JpaRepository<Agent, Long> {

	Optional<Agent> findByName(String name);

	boolean existsByName(String name);

	List<Agent> findAllByOrderByNameAsc();
}
