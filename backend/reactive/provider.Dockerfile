FROM eclipse-temurin:25.0.5.1_2-jdk-noble@sha256:c7eef3dfeb81468533ea48c67bddaa8c7ca916454259e4d0d734d12bcff8e125 AS build
ARG SERVICE
ARG PROVIDER
WORKDIR /workspace
COPY package-provider.sh .
COPY sql-provider-spi sql-provider-spi
COPY sql-provider-spring sql-provider-spring
COPY quarkus-persistence quarkus-persistence
COPY micronaut-persistence micronaut-persistence
COPY hibernate-persistence hibernate-persistence
COPY ${SERVICE}-service ${SERVICE}-service
RUN --mount=type=cache,target=/root/.m2,sharing=locked ./package-provider.sh "$SERVICE" "$PROVIDER" /bundle

FROM eclipse-temurin:25.0.5.1_2-jre-noble@sha256:2ec98aa522c472deadfd2b7c5b39bca680e33ef522a53a72f10789bdf89a6bb5
WORKDIR /app
RUN groupadd --system spring && useradd --system --gid spring --home-dir /app --shell /usr/sbin/nologin spring
COPY --from=build --chown=spring:spring /bundle/ ./
USER spring
ENTRYPOINT ["/app/start"]
