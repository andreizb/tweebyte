/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */
package ro.tweebyte.search;

import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.PriorityQueue;
import java.util.Set;

/** Search a continuous extent of ordered word trigrams using the stock pg_trgm word threshold. */
public final class WordSimilarity {
	private static final int NON_ASCII = -1;
	private static final int[] CRC = crcTable();
	public static final String CANDIDATES = """
			SELECT t.* FROM tweets t JOIN (
			    SELECT tweet_id FROM tweet_search_gram WHERE gram_key IN (:keys)
			    GROUP BY tweet_id HAVING MIN(gram_key) = -1 OR COUNT(*) >= :minimum
			) hits ON hits.tweet_id = t.id
			ORDER BY t.created_at DESC, t.id DESC
			""";

	private final Set<Integer> query;

	public WordSimilarity(String term) {
		this.query = new HashSet<>();
		for (int gram : trigrams(term)) {
			this.query.add(gram);
		}
	}

	public int minimum() {
		return (3 * this.query.size() + 4) / 5;
	}

	public boolean canMatch() {
		// A 255-character tweet contributes at most 256 padded word trigrams.
		return !this.query.isEmpty() && minimum() <= 256;
	}

	public List<Integer> candidateKeys() {
		var keys = new ArrayList<>(this.query);
		keys.add(NON_ASCII);
		return keys;
	}

	public float score(String content) {
		int[] grams = trigrams(content);
		if (grams.length == 0 || this.query.isEmpty()) {
			return 0;
		}
		// An optimum starts and ends on a matching trigram. Distinct keys, including
		// repeated grams inside an extent, contribute once to its union and intersection.
		Map<Integer, Integer> indices = new HashMap<>();
		boolean[] matches = new boolean[grams.length];
		int totalMatches = 0;
		for (int i = 0; i < grams.length; i++) {
			int key = grams[i];
			int index = indices.computeIfAbsent(key, unused -> indices.size());
			if (!matches[index] && this.query.contains(key)) {
				matches[index] = true;
				totalMatches++;
			}
			grams[i] = index;
		}
		if (totalMatches == 0) {
			return 0;
		}
		int[] seen = new int[indices.size()];
		float best = 0;
		for (int first = 0; first < grams.length; first++) {
			if (!matches[grams[first]]) {
				continue;
			}
			int common = 0;
			int extra = 0;
			for (int last = first; last < grams.length; last++) {
				int key = grams[last];
				if (seen[key] == first + 1) {
					continue;
				}
				seen[key] = first + 1;
				if (matches[key]) {
					common++;
					best = Math.max(best, (float) common / (this.query.size() + extra));
					if (best == 1) {
						return best;
					}
				}
				else {
					extra++;
				}
				if ((float) totalMatches / (this.query.size() + extra) <= best) {
					break;
				}
			}
		}
		return best;
	}

	private static int[] trigrams(String input) {
		int[] result = new int[input.length() + 1];
		int used = 0;
		int previous = ' ';
		int current = ' ';
		boolean inWord = false;
		for (int i = 0; i < input.length();) {
			int cp = input.codePointAt(i);
			i += Character.charCount(cp);
			if (Character.isLetterOrDigit(cp)) {
				int lower = Character.toLowerCase(cp);
				result[used++] = key(previous, current, lower);
				previous = current;
				current = lower;
				inWord = true;
			}
			else if (inWord) {
				result[used++] = key(previous, current, ' ');
				previous = current = ' ';
				inWord = false;
			}
		}
		if (inWord) {
			result[used++] = key(previous, current, ' ');
		}
		return Arrays.copyOf(result, used);
	}

	private static int[] crcTable() {
		int[] table = new int[256];
		for (int i = 0; i < table.length; i++) {
			int value = i;
			for (int bit = 0; bit < 8; bit++) {
				value = (value >>> 1) ^ ((value & 1) == 1 ? 0xedb88320 : 0);
			}
			table[i] = value;
		}
		return table;
	}

	private static int key(int a, int b, int c) {
		if ((a | b | c) < 128) {
			return (a << 16) | (b << 8) | c;
		}
		// pg_trgm stores three bytes of its legacy checksum for multibyte UTF-8 trigrams.
		int crc = -1;
		for (byte value : new String(new int[] { a, b, c }, 0, 3).getBytes(StandardCharsets.UTF_8)) {
			crc = (crc << 8) ^ CRC[(crc >>> 24) ^ Byte.toUnsignedInt(value)];
		}
		crc = ~crc;
		return ((crc & 255) << 16) | (crc & 0xff00) | ((crc >>> 16) & 255);
	}

	/** Accepts candidates in database timestamp/UUID order and retains the requested top page. */
	public final class Page<T> {
		private record Match<T>(T value, float score, long ordinal) {}

		private final Comparator<Match<T>> bestFirst = Comparator.<Match<T>>comparingDouble(Match::score)
				.reversed().thenComparingLong(Match::ordinal);
		private final PriorityQueue<Match<T>> retained = new PriorityQueue<>(bestFirst.reversed());
		private final long offset;
		private final int limit;
		private long ordinal;

		public Page(int limit, long offset) {
			if (limit < 1 || offset < 0) {
				throw new IllegalArgumentException("Invalid search page");
			}
			this.limit = limit;
			this.offset = offset;
		}

		public void accept(T value, String content) {
			float similarity = score(content);
			if (similarity >= 0.6f) {
				var match = new Match<>(value, similarity, this.ordinal);
				if (this.retained.size() < this.offset + this.limit) {
					this.retained.add(match);
				}
				else if (this.bestFirst.compare(match, this.retained.element()) < 0) {
					this.retained.remove();
					this.retained.add(match);
				}
			}
			this.ordinal++;
		}

		public List<T> results() {
			return this.retained.stream().sorted(this.bestFirst).skip(this.offset).limit(this.limit).map(Match::value).toList();
		}
	}
}
