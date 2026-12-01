package ro.tweebyte.tweetservice;

import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.context.annotation.Bean;

@SpringBootApplication
public class PortableApplication {
    public static void main(String[] args) {
        SpringApplication.run(PortableApplication.class, args);
    }

    @Bean(destroyMethod = "close")
    ExecutorService ioExecutor(@Value("${collections.threads}") String mode,
            @Value("${collections.platform-threads}") int workers) {
        return switch (mode) {
            case "platform" -> Executors.newFixedThreadPool(workers, Thread.ofPlatform().name("collections-", 0).factory());
            case "virtual" -> Executors.newVirtualThreadPerTaskExecutor();
            default -> throw new IllegalArgumentException("Expected platform or virtual JDBC workers");
        };
    }
}
