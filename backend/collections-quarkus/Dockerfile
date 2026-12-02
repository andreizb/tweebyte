FROM eclipse-temurin:25.0.5.1_2-jdk-noble@sha256:c7eef3dfeb81468533ea48c67bddaa8c7ca916454259e4d0d734d12bcff8e125 AS build
WORKDIR /src
ARG COLLECTION_FETCH_BATCH=1
ARG COLLECTION_ENGINE=postgresql
ARG COLLECTION_READ_ROUTING=primary
ENV QUARKUS_HIBERNATE_ORM_FETCH_BATCH_SIZE=${COLLECTION_FETCH_BATCH}
COPY backend/reactive/tweet-service/.mvn .mvn
COPY backend/reactive/tweet-service/mvnw backend/collections-quarkus/pom.xml ./
COPY backend/collections-quarkus/src src
RUN --mount=type=cache,target=/root/.m2,sharing=locked \
    case "$COLLECTION_ENGINE" in \
      postgresql) set -- ;; \
      mysql|mariadb|sqlserver|oracle) set -- "-Pcollections-$COLLECTION_ENGINE" ;; \
      *) exit 2 ;; \
    esac && \
    case "$COLLECTION_READ_ROUTING" in \
      primary) ;; standby) set -- "$@" "-Dquarkus.profile=replica" ;; *) exit 2 ;; \
    esac && ./mvnw -B -ntp "$@" package
FROM eclipse-temurin:25.0.5.1_2-jre-noble@sha256:2ec98aa522c472deadfd2b7c5b39bca680e33ef522a53a72f10789bdf89a6bb5
WORKDIR /app
COPY --from=build /src/target/quarkus-app/ ./
USER 65532:65532
ENTRYPOINT ["java","-jar","quarkus-run.jar"]
