/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */
package ro.tweebyte.persistence.quarkus;

import java.lang.reflect.Method;

import io.quarkus.runtime.Quarkus;
import io.quarkus.runtime.QuarkusApplication;
import io.quarkus.runtime.ShutdownEvent;
import io.quarkus.runtime.annotations.QuarkusMain;
import jakarta.enterprise.context.ApplicationScoped;
import jakarta.enterprise.event.Observes;

/**
 * Optional Quarkus host for the existing Spring HTTP/business service. Quarkus starts
 * first and owns CDI/Vert.x; the selected Spring Boot application then starts in the
 * same process and obtains the SQL provider through {@link QuarkusSqlProviderFactory}.
 *
 * Select the existing domain application with -Dtweebyte.spring.application-class=... .
 */
@QuarkusMain(name = "tweebyte-spring-service")
@ApplicationScoped
public class QuarkusSpringServiceMain implements QuarkusApplication {
    private volatile Object springContext;

    public static void main(String... args) {
        Quarkus.run(QuarkusSpringServiceMain.class, args);
    }

    @Override
    public int run(String... args) throws Exception {
        String applicationClassName = System.getProperty("tweebyte.spring.application-class");
        if (applicationClassName == null || applicationClassName.isBlank()) {
            throw new IllegalStateException("Set tweebyte.spring.application-class to a service @SpringBootApplication class");
        }
        ClassLoader loader = Thread.currentThread().getContextClassLoader();
        Class<?> springApplicationType = Class.forName("org.springframework.boot.SpringApplication", true, loader);
        Class<?> applicationType = Class.forName(applicationClassName, true, loader);
        Object springApplication = springApplicationType.getConstructor(Class[].class)
                .newInstance((Object) new Class<?>[] { applicationType });
        Method run = springApplicationType.getMethod("run", String[].class);
        this.springContext = run.invoke(springApplication, (Object) args);
        Quarkus.waitForExit();
        return 0;
    }

    void onStop(@Observes ShutdownEvent ignored) {
        Object context = this.springContext;
        if (context != null) {
            try {
                context.getClass().getMethod("close").invoke(context);
            } catch (ReflectiveOperationException failure) {
                throw new IllegalStateException("Could not close the embedded Spring application context", failure);
            }
        }
    }
}
