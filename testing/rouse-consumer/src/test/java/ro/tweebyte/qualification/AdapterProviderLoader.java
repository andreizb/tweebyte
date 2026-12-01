package ro.tweebyte.qualification;

import java.util.List;
import java.util.ServiceLoader;

final class AdapterProviderLoader {
    private AdapterProviderLoader() {
    }

    static FixtureAdapter load(String requestedAdapter) {
        List<FixtureAdapter> matches = ServiceLoader.load(FixtureAdapter.class)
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
