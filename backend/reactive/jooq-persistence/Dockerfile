FROM eclipse-temurin:25.0.5.1_2-jdk-noble@sha256:c7eef3dfeb81468533ea48c67bddaa8c7ca916454259e4d0d734d12bcff8e125 AS build
ARG TWEEBYTE_SERVICE
WORKDIR /workspace/service
COPY ${TWEEBYTE_SERVICE}/.mvn ./.mvn
COPY ${TWEEBYTE_SERVICE}/mvnw ${TWEEBYTE_SERVICE}/pom.xml ${TWEEBYTE_SERVICE}/lombok.config ./
COPY ${TWEEBYTE_SERVICE}/src ./src
COPY jooq-persistence/src /workspace/jooq-persistence/src
RUN --mount=type=cache,target=/root/.m2,sharing=locked ./mvnw -B -ntp -Pjooq -DskipTests package

FROM eclipse-temurin:25.0.5.1_2-jre-noble@sha256:2ec98aa522c472deadfd2b7c5b39bca680e33ef522a53a72f10789bdf89a6bb5
WORKDIR /app
RUN groupadd --system spring && useradd --system --gid spring --home-dir /app --shell /usr/sbin/nologin spring
COPY --from=build --chown=spring:spring /workspace/service/target/*.jar /app/app.jar
USER spring
ENTRYPOINT ["java", "-jar", "/app/app.jar"]
