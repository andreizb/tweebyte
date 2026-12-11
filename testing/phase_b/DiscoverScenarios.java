import io.cucumber.core.gherkin.messages.GherkinMessagesFeatureParser;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.UUID;

/** Discover executable scenarios, including each example row, without loading application step definitions. */
public final class DiscoverScenarios {
    private static String quote(String value) {
        return "\"" + value.replace("\"", "\"\"") + "\"";
    }

    public static void main(String[] args) throws Exception {
        var root = Path.of(args[0]);
        var parser = new GherkinMessagesFeatureParser();
        try (var files = Files.walk(root)) {
            for (var file : files.filter(p -> p.toString().endsWith(".feature")).sorted().toList()) {
                var name = root.relativize(file).toString();
                try (var source = Files.newInputStream(file)) {
                    var feature = parser.parse(file.toUri(), source, UUID::randomUUID).orElseThrow();
                    for (var scenario : feature.getPickles()) {
                        System.out.println(quote(name) + "," + scenario.getLocation().getLine() + "," + quote(scenario.getName()));
                    }
                }
            }
        }
    }
}
