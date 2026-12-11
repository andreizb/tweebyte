/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.search;

import java.util.StringJoiner;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class WordSimilarityTests {

	// Independently evaluated with pg_trgm 1.6, UTF8, en_US.utf8 and the stock 0.6 word threshold.
	@ParameterizedTest
	@CsvSource(delimiter = '|', value = {
			"''|''|0", "---|words|0", "a|a-a|1", "qxvmark|a QXVMARK record|1",
			"qxvmark|abcqxvmarkxyz|0.625", "qxvmark|qxv mark|0.54545456", "qxvmark|qxvma|0.625",
			"word|two words|0.8", "repeat|REPEAT, REPEAT!|1", "ab-ab|ab ab|1",
			"François|Un françois ici|1", "școală|ȘCOALĂ|1", "Ωμέγα|ωμέγα|1",
			"東京|猫と東京|0.33333334", "é|é|0", "👋|🙂|0" })
	void matchesPostgresqlWordScore(String query, String candidate, float expected) {
		assertThat(new WordSimilarity(query).score(candidate)).isEqualTo(expected);
	}

	@Test
	void generatesTheDatabaseKeysAndRejectsQueriesLargerThanATweetCanMatch() {
		WordSimilarity query = new WordSimilarity("ȘCOALĂ");
		assertThat(query.candidateKeys()).containsExactlyInAnyOrder(378840, 6516577, 7299436, 8705993,
				9965049, 11347263, 13201514, -1);
		assertThat(query.minimum()).isEqualTo(5);
		assertThat(query.canMatch()).isTrue();
		assertThat(new WordSimilarity("  --  ").canMatch()).isFalse();
		var terms = new StringJoiner(" ");
		for (int i = 0; i < 1000; i++) {
			terms.add(Integer.toString(i));
		}
		assertThat(new WordSimilarity(terms.toString()).canMatch()).isFalse();
	}

	@Test
	void retainsHighestScoresAndBreaksTiesByInputOrderAcrossPages() {
		WordSimilarity query = new WordSimilarity("qxvmark");
		assertThatThrownBy(() -> query.new Page<String>(0, 0)).isInstanceOf(IllegalArgumentException.class);
		assertThatThrownBy(() -> query.new Page<String>(1, -1)).isInstanceOf(IllegalArgumentException.class);
		var page = query.new Page<String>(1, 1);
		page.accept("below threshold", "qxv mark");
		page.accept("prefix", "qxvma");
		page.accept("first exact", "qxvmark first");
		page.accept("second exact", "second QXVMARK");
		page.accept("later exact", "later qxvmark");
		assertThat(page.results()).containsExactly("second exact");
	}

}
