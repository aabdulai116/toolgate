package dev.toolgate.audit;

import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.boot.testcontainers.service.connection.ServiceConnection;
import org.springframework.context.annotation.Bean;
import org.testcontainers.containers.GenericContainer;
import org.testcontainers.postgresql.PostgreSQLContainer;
import org.testcontainers.utility.DockerImageName;

/**
 * A real Postgres and a real Redis in Docker for the tests, the same images as
 * docker-compose.yml. ServiceConnection points Spring's settings at them.
 */
@TestConfiguration(proxyBeanMethods = false)
public class TestServices {

	static final String POSTGRES_IMAGE = "postgres:18.7-alpine3.25@sha256:8b91ad9fee480dd9c050dd82285299bd6922db2a7cf19afb00fdb936ec561ce5";
	static final String REDIS_IMAGE = "redis:8.8.6-alpine@sha256:4b830f6ad71812b89ad3b7763b41db50258020b466deed3be33cfd60b40a0180";

	@Bean
	@ServiceConnection
	PostgreSQLContainer postgres() {
		return new PostgreSQLContainer(DockerImageName.parse(POSTGRES_IMAGE).asCompatibleSubstituteFor("postgres"))
			.withInitScript("test-roles.sql");
	}

	@Bean
	@ServiceConnection(name = "redis")
	GenericContainer<?> redis() {
		return new GenericContainer<>(DockerImageName.parse(REDIS_IMAGE)).withExposedPorts(6379);
	}
}
