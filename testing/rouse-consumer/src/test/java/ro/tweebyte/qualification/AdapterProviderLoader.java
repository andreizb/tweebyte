package ro.tweebyte.qualification;

import java.net.URLClassLoader;
import java.nio.file.Path;
import java.util.List;
import java.util.Set;
import java.util.ServiceLoader;

final class AdapterProviderLoader {
    private AdapterProviderLoader() {
    }

    static FixtureAdapter load(String requestedAdapter) throws Exception {
        String externalClasspath = System.getProperty("rouse.provider.classpath", "").trim();
        ClassLoader providerLoader = FixtureAdapter.class.getClassLoader();
        if (!externalClasspath.isEmpty()) {
            java.util.List<java.net.URL> urls = new java.util.ArrayList<>();
            for (String entry : externalClasspath.split(java.util.regex.Pattern.quote(java.io.File.pathSeparator))) {
                Path path = Path.of(entry).toAbsolutePath().normalize();
                if (!path.toFile().exists()) {
                    throw new IllegalStateException("Provider classpath entry does not exist: " + path);
                }
                urls.add(path.toUri().toURL());
            }
            providerLoader = new URLClassLoader(urls.toArray(java.net.URL[]::new), providerLoader);
        } else if (!Set.of("reference-jdbc", "reference-vertx", "reference-jooq-r2dbc",
                "reference-hr-stage", "reference-hr-mutiny")
                .contains(requestedAdapter)) {
            throw new IllegalStateException("Adapter '" + requestedAdapter
                    + "' requires a real provider from the existing local install. Set -Drouse.provider.classpath"
                    + " to local provider JARs/classes;"
                    + " missing providers fail closed and are never replaced by the reference backend.");
        }

        List<FixtureAdapter> matches = ServiceLoader.load(FixtureAdapter.class, providerLoader)
                .stream().map(ServiceLoader.Provider::get)
                .filter(provider -> provider.adapterId().equals(requestedAdapter))
                .toList();
        if (matches.size() != 1) {
            throw new IllegalStateException("Expected exactly one provider for '" + requestedAdapter
                    + "', found " + matches.size() + ". Provider JAR must register a real implementation in "
                    + "META-INF/services/" + FixtureAdapter.class.getName() + ".");
        }
        return matches.getFirst();
    }
}
