package ro.tweebyte.tweetservice;

import java.util.concurrent.Executor;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.context.annotation.Bean;
import org.springframework.core.env.Environment;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;

@SpringBootApplication
public class PortableApplication {
    public static void main(String[] args) {
        SpringApplication.run(PortableApplication.class, args);
    }

    @Bean(destroyMethod = "close")
    PortablePools dataSource(Environment env) { return new PortablePools(env); }

    @Bean
    Executor ioExecutor(@Qualifier("workerThreads") ExecutorService workers) {
        return task -> {
            String route = RequestContextHolder.getRequestAttributes() instanceof ServletRequestAttributes attributes
                    ? (String) attributes.getRequest().getAttribute(ReadPreference.ATTRIBUTE) : null;
            workers.execute(() -> ScopedValue.where(ReadPreference.ROUTE,route == null ? "primary" : route).run(task));
        };
    }

    @Bean(destroyMethod = "close")
    ExecutorService workerThreads(@Value("${collections.threads}") String mode,
            @Value("${collections.platform-threads}") int workers) {
        return switch (mode) {
            case "platform" -> Executors.newFixedThreadPool(workers, Thread.ofPlatform().name("collections-", 0).factory());
            case "virtual" -> Executors.newVirtualThreadPerTaskExecutor();
            default -> throw new IllegalArgumentException("Expected platform or virtual JDBC workers");
        };
    }
}
