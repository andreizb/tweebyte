package ro.tweebyte.tweetservice.collections;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpMethod;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ServerWebExchange;
import org.springframework.web.server.WebFilter;
import org.springframework.web.server.WebFilterChain;
import reactor.core.publisher.Mono;

@Component
class ReadPreferenceFilter implements WebFilter {
    private final String defaultRoute;

    ReadPreferenceFilter(@Value("${collections.read-route}") String defaultRoute) {
        if (!defaultRoute.equals("primary") && !defaultRoute.equals("standby")) throw new IllegalArgumentException("Invalid route");
        this.defaultRoute=defaultRoute;
    }

    @Override public Mono<Void> filter(ServerWebExchange exchange, WebFilterChain chain) {
        String route="primary";
        if (exchange.getRequest().getMethod()==HttpMethod.GET && exchange.getRequest().getPath().value().startsWith("/collections/")) {
            String preference=exchange.getRequest().getHeaders().getFirst("X-Tweebyte-Read-Preference");
            route=preference==null ? defaultRoute : preference;
            if (!(route.equals("primary") || route.equals("standby") && defaultRoute.equals("standby"))) {
                exchange.getResponse().setStatusCode(route.equals("standby") ? HttpStatus.SERVICE_UNAVAILABLE : HttpStatus.BAD_REQUEST);
                return exchange.getResponse().setComplete();
            }
        }
        String selected=route;
        return chain.filter(exchange).contextWrite(ctx -> ctx.put(ReactivePools.ROUTE,selected));
    }
}
