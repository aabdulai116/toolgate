# Build from this folder: docker build services/audit-service
# Stage 1 builds the jar with the full JDK and Maven.
FROM eclipse-temurin:25.0.5.1_2-jdk@sha256:a3004be8af9de358fb952d3535a3c3475d16d32430b9dff29f91a6fb8f9c8677 AS build
# The same Maven version as .mvn/wrapper/maven-wrapper.properties. We don't use
# ./mvnw here: this image has no unzip, so the wrapper switches to the .tar.gz
# download but still checks it against the .zip checksum, and always fails.
# Docker checks this file against its SHA-256 instead.
ADD --checksum=sha256:b1700e1b386c37af31b844749c33b478b7074646af6bd7f399eede47538176a1 \
    https://repo.maven.apache.org/maven2/org/apache/maven/apache-maven/3.10.3/apache-maven-3.10.3-bin.tar.gz \
    /tmp/maven.tar.gz
RUN tar -xzf /tmp/maven.tar.gz -C /opt && rm /tmp/maven.tar.gz
ENV PATH=/opt/apache-maven-3.10.3/bin:$PATH
WORKDIR /build
COPY pom.xml ./
# Downloading the libraries first, in their own layer, means a code change
# doesn't download them all again.
RUN mvn -B -q dependency:go-offline
COPY src src
# Tests run before this, in the normal build (./mvnw test) and in CI.
RUN mvn -B -q -DskipTests package && cp target/audit-service-*.jar /build/app.jar

# Stage 2 runs the jar on the much smaller JRE (no compiler, no Maven).
FROM eclipse-temurin:25.0.5.1_2-jre-alpine@sha256:69c2a26e9894016e274c880fa542956d005b3755f84db765145185e87405bd89
RUN addgroup -S toolgate && adduser -S -G toolgate -u 10001 toolgate
COPY --from=build /build/app.jar /app/app.jar
ENV HOST=0.0.0.0 \
    PORT=8091
USER 10001
EXPOSE 8091
CMD ["java", "-jar", "/app/app.jar"]
