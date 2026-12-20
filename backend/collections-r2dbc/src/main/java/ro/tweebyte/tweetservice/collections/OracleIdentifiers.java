package ro.tweebyte.tweetservice.collections;

import org.springframework.beans.factory.config.BeanPostProcessor;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.data.r2dbc.mapping.R2dbcMappingContext;

/** The portable Oracle DDL creates ordinary unquoted identifiers, folded to uppercase by the server. */
@Configuration(proxyBeanMethods = false)
@ConditionalOnProperty(name = "collections.engine", havingValue = "oracle")
class OracleIdentifiers {
    @Bean
    static BeanPostProcessor unquotedFixtureIdentifiers() {
        return new BeanPostProcessor() {
            @Override
            public Object postProcessBeforeInitialization(Object bean, String name) {
                if (bean instanceof R2dbcMappingContext mapping) mapping.setForceQuote(false);
                return bean;
            }
        };
    }
}
