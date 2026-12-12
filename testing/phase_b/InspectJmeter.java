/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Collection;
import java.util.List;
import java.util.Map;
import java.util.Properties;

import groovy.json.JsonOutput;
import groovy.lang.GroovyClassLoader;
import groovy.lang.GroovySystem;
import org.apache.jmeter.engine.util.CompoundVariable;
import org.apache.jmeter.modifiers.JSR223PreProcessor;
import org.apache.jmeter.protocol.http.control.HeaderManager;
import org.apache.jmeter.protocol.http.sampler.HTTPSamplerBase;
import org.apache.jmeter.save.SaveService;
import org.apache.jmeter.testbeans.TestBeanHelper;
import org.apache.jmeter.threads.JMeterContextService;
import org.apache.jmeter.threads.JMeterVariables;
import org.apache.jmeter.threads.ThreadGroup;
import org.apache.jmeter.util.JMeterUtils;
import org.apache.jmeter.util.JSR223TestElement;
import org.apache.jorphan.collections.HashTree;
import org.apache.jorphan.collections.SearchByClass;

/** Loads generated plans with Apache JMeter without starting its test engine. */
public class InspectJmeter {

    public static void main(String[] args) throws Exception {
        Path home = Path.of(args[0]);
        JMeterUtils.setJMeterHome(home.toString());
        JMeterUtils.loadJMeterProperties(home.resolve("bin/jmeter.properties").toString());
        JMeterUtils.initLocale();
        for (int i = 1; i < args.length; i++) {
            Path folder = Path.of(args[i]);
            HashTree tree = SaveService.loadTree(folder.resolve("plan.jmx").toFile());
            List<HTTPSamplerBase> samplers = List.copyOf(find(tree, HTTPSamplerBase.class));
            if (find(tree, ThreadGroup.class).size() != 1 || samplers.size() != 1 || !samplers.getFirst().isEnabled()) {
                throw new IllegalStateException("Expected one thread group and one enabled HTTP sampler in " + folder);
            }
            int scripts = 0;
            try (var groovy = new GroovyClassLoader()) {
                for (JSR223TestElement script : find(tree, JSR223TestElement.class)) {
                    TestBeanHelper.prepare(script);
                    if (!"groovy".equals(script.getScriptLanguage()) || script.getScript().isBlank()) {
                        throw new IllegalStateException("Unexpected scripting language or empty script in " + folder);
                    }
                    groovy.parseClass(script.getScript());
                    scripts++;
                }
            }
            var properties = new Properties();
            try (var reader = Files.newBufferedReader(folder.resolve("target.properties"))) {
                properties.load(reader);
            }
            List<String> inputs = new ArrayList<>();
            for (String name : properties.stringPropertyNames()) {
                if (name.endsWith("_file")) {
                    String value = properties.getProperty(name);
                    try (var lines = Files.newBufferedReader(folder.resolve(value))) {
                        if (lines.readLine() == null || lines.readLine() == null) {
                            throw new IllegalStateException("Empty JMeter CSV input " + value);
                        }
                    }
                    inputs.add(value);
                }
            }
            HTTPSamplerBase sampler = samplers.getFirst();
            var result = Map.of("workload", folder.getFileName().toString(), "jmeter", JMeterUtils.getJMeterVersion(),
                    "jdk", Runtime.version().toString(), "method", sampler.getMethod(), "path", sampler.getPath(),
                    "groovy", GroovySystem.getVersion(), "groovy_scripts_compiled", scripts, "inputs", inputs,
                    "follow_pairs_checked", checkFollowPairs(tree, folder, properties));
            System.out.println("TWEEBYTE_INSPECT " + JsonOutput.toJson(result));
        }
    }

    private static int checkFollowPairs(HashTree tree, Path folder, Properties properties) throws Exception {
        var processors = find(tree, JSR223PreProcessor.class);
        if (processors.isEmpty()) {
            return 0;
        }
        Path cohort = folder.resolve(properties.getProperty("user_ids_file")).normalize();
        List<String> actors;
        try (var lines = Files.lines(cohort)) {
            actors = lines.skip(1).limit(3).toList();
        }
        if (actors.size() < 3 || actors.stream().distinct().count() != 3 || processors.size() != 1) {
            throw new IllegalStateException("Expected one follow-pair generator and three distinct seeded users");
        }
        JMeterUtils.setProperty("user_ids_file", cohort.toString());
        var vars = new JMeterVariables();
        JMeterContextService.getContext().setVariables(vars);
        for (int i = 0; i < 2; i++) {
            String followed = actors.get(i + 1);
            JMeterUtils.setProperty("gateway_token." + followed, "offline-owner-" + i);
            processors.iterator().next().process();
            if (!actors.get(i).equals(vars.get("followerId")) || !followed.equals(vars.get("followedId"))) {
                throw new IllegalStateException("JMeter selected a different pair from the installed fixture");
            }
            for (HeaderManager manager : find(tree, HeaderManager.class)) {
                for (int h = 0; h < manager.size(); h++) {
                    var header = manager.get(h);
                    if ("Authorization".equalsIgnoreCase(header.getName())
                            && !("Bearer offline-owner-" + i).equals(new CompoundVariable(header.getValue()).execute())) {
                        throw new IllegalStateException("JMeter selected a different token from the route owner");
                    }
                }
            }
        }
        return 2;
    }

    private static <T> Collection<T> find(HashTree tree, Class<T> type) {
        var matches = new SearchByClass<>(type);
        tree.traverse(matches);
        return matches.getSearchResults();
    }
}
