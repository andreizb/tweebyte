package ro.tweebyte.tweetservice;

import java.io.IOException;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

@Component
class ReadPreference extends OncePerRequestFilter {
    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
            throws ServletException, IOException {
        String route = request.getHeader("X-Tweebyte-Read-Preference");
        if ("GET".equals(request.getMethod()) && request.getRequestURI().startsWith("/collections/")
                && route != null && !route.equals("primary")) {
            response.sendError(route.equals("standby") ? 503 : 400);
            return;
        }
        chain.doFilter(request, response);
    }
}
