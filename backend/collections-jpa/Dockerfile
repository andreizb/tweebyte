FROM eclipse-temurin:25.0.5.1_2-jdk-noble@sha256:c7eef3dfeb81468533ea48c67bddaa8c7ca916454259e4d0d734d12bcff8e125 AS build
WORKDIR /src
COPY backend/reactive/tweet-service/.mvn /src/.mvn
COPY backend/reactive/tweet-service/mvnw /src/mvnw
COPY backend/collections-jpa backend/collections-jpa
COPY backend/async/tweet-service/src/main/java/ro/tweebyte/tweetservice/collections backend/async/tweet-service/src/main/java/ro/tweebyte/tweetservice/collections
COPY backend/async/tweet-service/src/main/java/ro/tweebyte/tweetservice/repository/*TweetAccess.java backend/async/tweet-service/src/main/java/ro/tweebyte/tweetservice/repository/
RUN --mount=type=cache,target=/root/.m2,sharing=locked ./mvnw -B -ntp -f backend/collections-jpa/pom.xml package
FROM eclipse-temurin:25.0.5.1_2-jre-noble@sha256:2ec98aa522c472deadfd2b7c5b39bca680e33ef522a53a72f10789bdf89a6bb5
WORKDIR /app
COPY --from=build /src/backend/collections-jpa/target/collections-jpa-1.0.0.jar /app/service.jar
USER 65532:65532
ENTRYPOINT ["java","-jar","/app/service.jar"]
