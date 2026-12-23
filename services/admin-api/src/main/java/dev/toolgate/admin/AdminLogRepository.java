package dev.toolgate.admin;

import java.util.List;

import org.springframework.data.jpa.repository.JpaRepository;

public interface AdminLogRepository extends JpaRepository<AdminLogEntry, Long> {

	List<AdminLogEntry> findAllByOrderByIdAsc();
}
