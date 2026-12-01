package ro.tweebyte.tweetservice.collections;

import org.springframework.http.HttpMethod;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ServerWebExchange;
import org.springframework.web.server.WebFilter;
import org.springframework.web.server.WebFilterChain;
import reactor.core.publisher.Mono;

@Component
class ReadPreferenceFilter implements WebFilter {
    @Override public Mono<Void> filter(ServerWebExchange exchange, WebFilterChain chain) {
        String preference=exchange.getRequest().getHeaders().getFirst("X-Tweebyte-Read-Preference");
        if (exchange.getRequest().getMethod()==HttpMethod.GET && exchange.getRequest().getPath().value().startsWith("/collections/")
                && preference!=null && !preference.equals("primary")) {
            exchange.getResponse().setStatusCode(preference.equals("standby") ? HttpStatus.SERVICE_UNAVAILABLE : HttpStatus.BAD_REQUEST);
            return exchange.getResponse().setComplete();
        }
        return chain.filter(exchange);
    }
}
