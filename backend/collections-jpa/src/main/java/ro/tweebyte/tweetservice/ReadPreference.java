package ro.tweebyte.tweetservice;

import java.io.IOException;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

@Component
class ReadPreference extends OncePerRequestFilter {
    static final String ATTRIBUTE = ReadPreference.class.getName();
    static final ScopedValue<String> ROUTE = ScopedValue.newInstance();
    private final String defaultRoute;

    ReadPreference(@Value("${collections.read-route}") String defaultRoute) {
        if (!defaultRoute.equals("primary") && !defaultRoute.equals("standby")) throw new IllegalArgumentException("Invalid route");
        this.defaultRoute = defaultRoute;
    }

    static String active() { return ROUTE.orElse("primary"); }

    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
            throws ServletException, IOException {
        String route = "primary";
        if ("GET".equals(request.getMethod()) && request.getRequestURI().startsWith("/collections/")) {
            String requested = request.getHeader("X-Tweebyte-Read-Preference");
            route = requested == null ? defaultRoute : requested;
            if (!(route.equals("primary") || route.equals("standby") && defaultRoute.equals("standby"))) {
                response.sendError(route.equals("standby") ? 503 : 400);
                return;
            }
        }
        request.setAttribute(ATTRIBUTE,route);
        chain.doFilter(request, response);
    }
}
