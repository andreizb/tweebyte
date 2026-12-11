/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */
import java.io.BufferedReader;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Base64;
import java.util.HashSet;
import java.util.Set;

import ro.tweebyte.search.WordSimilarity;

/** Compare the application implementation with independent results from a live pg_trgm extension. */
public class CheckScores {
    public static void main(String[] args) throws Exception {
        int checked = 0;
        try (BufferedReader input = Files.newBufferedReader(Path.of(args[0]))) {
            for (String line; (line = input.readLine()) != null;) {
                String[] fields = line.split("\t", -1);
                String term = new String(Base64.getDecoder().decode(fields[0]), StandardCharsets.UTF_8);
                String text = new String(Base64.getDecoder().decode(fields[1]), StandardCharsets.UTF_8);
                var query = new WordSimilarity(term);
                Set<Integer> keys = new HashSet<>(query.candidateKeys());
                keys.remove(-1);
                Set<Integer> expectedKeys = new HashSet<>();
                if (!fields[2].isEmpty()) {
                    for (String key : fields[2].split(",")) {
                        expectedKeys.add(Integer.valueOf(key));
                    }
                }
                float actual = query.score(text);
                float expected = Float.parseFloat(fields[3]);
                if (!keys.equals(expectedKeys) || Float.compare(actual, expected) != 0
                        || (actual >= 0.6f) != Boolean.parseBoolean(fields[4])) {
                    throw new AssertionError("case " + checked + " [" + term + "] [" + text + "], expected "
                            + expected + " " + expectedKeys + ", observed " + actual + " " + keys);
                }
                checked++;
            }
        }
        System.out.println("Verified " + checked + " PostgreSQL word-similarity results and trigram sets.");
    }
}
