FROM eclipse-temurin:25.0.5.1_2-jdk-noble@sha256:c7eef3dfeb81468533ea48c67bddaa8c7ca916454259e4d0d734d12bcff8e125 AS java25
FROM java25 AS build
ARG ROLE
ARG HOST
WORKDIR /src
COPY backend backend
COPY deployment/phase-b/package-native.sh /src/package-native.sh
RUN --mount=type=cache,target=/root/.m2,sharing=locked bash /src/package-native.sh "$ROLE" "$HOST" /bundle

FROM scratch AS artifacts
COPY --from=build /bundle/ /

FROM java25 AS runtime
WORKDIR /app
USER 65532:65532

# These targets consume the verified binary-only contexts produced by image_bundle.py.
FROM runtime AS frozen-classpath
COPY bundle/ ./
ENTRYPOINT ["/app/start"]

FROM frozen-classpath AS frozen-boot
ENTRYPOINT ["java", "-jar", "/app/app.jar"]

FROM frozen-boot AS frozen-jar

FROM runtime AS source-runtime
COPY --from=build /bundle/ ./
ENTRYPOINT ["/app/start"]
