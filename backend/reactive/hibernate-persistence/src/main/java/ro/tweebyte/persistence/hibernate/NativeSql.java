package ro.tweebyte.persistence.hibernate;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.lang.reflect.Array;
import java.math.BigDecimal;
import java.time.Instant;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.OffsetDateTime;
import java.util.Collection;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import ro.tweebyte.persistence.spi.AsyncSqlProvider.Parameter;

/** SQL marker adaptation and result projection classification shared by Stage and Mutiny. */
final class NativeSql {
	private static final Pattern MARKER = Pattern.compile("\\$([1-9][0-9]*)");

	private NativeSql() {}

	static BoundSql bind(String sql, List<Parameter> parameters) {
		Matcher matcher = MARKER.matcher(sql);
		StringBuffer rewritten = new StringBuffer(sql.length());
		List<Parameter> boundParameters = new ArrayList<>(parameters);
		while (matcher.find()) {
			int index = Integer.parseInt(matcher.group(1));
			if (index > parameters.size()) {
				throw new IllegalArgumentException("SQL marker $" + index + " has no supplied parameter");
			}
			Parameter parameter = boundParameters.get(index - 1);
			String placeholder;
			if (isUnnestArgument(sql, index)) {
				parameter = arrayParameter(parameter);
				boundParameters.set(index - 1, parameter);
				placeholder = hasExplicitUnnestCast(sql, index) ? "?" + index
					: "cast(?" + index + " as " + postgresArrayType(parameter.type().getComponentType()) + ")";
			}
			else placeholder = parameter.value() == null
				? "cast(?" + index + " as " + postgresType(parameter.type()) + ")" : "?" + index;
			matcher.appendReplacement(rewritten, Matcher.quoteReplacement(placeholder));
		}
		matcher.appendTail(rewritten);
		return new BoundSql(rewritten.toString(), List.copyOf(boundParameters));
	}

	private static boolean isUnnestArgument(String sql, int index) {
		return Pattern.compile("(?is)\\bunnest\\s*\\(\\s*(?:cast\\s*\\(\\s*)?\\$" + index + "\\b").matcher(sql).find();
	}

	private static boolean hasExplicitUnnestCast(String sql, int index) {
		return Pattern.compile("(?is)\\bunnest\\s*\\(\\s*cast\\s*\\(\\s*\\$" + index + "\\s+as\\s+uuid\\s*\\[\\s*]\\s*\\)").matcher(sql).find();
	}

	private static Parameter arrayParameter(Parameter parameter) {
		Object value = parameter.value();
		if (value != null && value.getClass().isArray()) return parameter;
		if (!(value instanceof Collection<?> values)) {
			throw new IllegalArgumentException("unnest SQL parameters must be a PostgreSQL array or a collection");
		}
		Class<?> component = parameter.type() != null && parameter.type().isArray()
			? parameter.type().getComponentType() : null;
		if (component == null) {
			for (Object element : values) {
				if (element != null) {
					component = element.getClass();
					break;
				}
			}
		}
		// Tweebyte's unnest input is the UUID tweet-id list used for interaction lookup.
		if (component == null) component = java.util.UUID.class;
		postgresArrayType(component);
		Object array = Array.newInstance(component, values.size());
		int offset = 0;
		for (Object element : values) Array.set(array, offset++, element);
		return new Parameter(array, array.getClass());
	}

	private static String postgresArrayType(Class<?> component) {
		return postgresType(component) + "[]";
	}

	private static String postgresType(Class<?> type) {
		if (type == null) throw new IllegalArgumentException("Null SQL bindings must declare a Java type");
		if (type == String.class || type == Character.class || type == char.class) return "varchar";
		if (type == java.util.UUID.class) return "uuid";
		if (type == Boolean.class || type == boolean.class) return "boolean";
		if (type == Byte.class || type == byte.class || type == Short.class || type == short.class) return "int2";
		if (type == Integer.class || type == int.class) return "int4";
		if (type == Long.class || type == long.class) return "int8";
		if (type == Float.class || type == float.class) return "float4";
		if (type == Double.class || type == double.class) return "float8";
		if (type == BigDecimal.class) return "numeric";
		if (type == LocalDate.class || type == java.sql.Date.class) return "date";
		if (type == LocalDateTime.class || type == java.sql.Timestamp.class) return "timestamp";
		if (type == OffsetDateTime.class || type == Instant.class) return "timestamptz";
		if (type == byte[].class) return "bytea";
		if (type == java.util.UUID[].class) return "uuid[]";
		throw new IllegalArgumentException("Unsupported Java type for a null PostgreSQL binding: " + type.getName());
	}

	static boolean returnsRows(String sql) {
		String statement = sql.stripLeading();
		String first = firstTopLevelCommand(statement);
		if (first.equals("SELECT")) return true;
		if (!(first.equals("INSERT") || first.equals("UPDATE") || first.equals("DELETE"))) return false;
		int commandAt = topLevelWordIndex(statement, first);
		return containsTopLevelWord(statement.substring(commandAt + first.length()), "RETURNING");
	}

	static List<String> columns(String sql) {
		String statement = sql.stripLeading();
		String command = firstTopLevelCommand(statement);
		String upper = statement.toUpperCase(Locale.ROOT);
		int projectionStart;
		int projectionEnd;
		if (command.equals("SELECT")) {
			projectionStart = topLevelWordIndex(statement, "SELECT") + "SELECT".length();
			projectionEnd = topLevelWordIndexAfter(statement, "FROM", projectionStart);
		}
		else {
			int returningAt = topLevelWordIndexAfter(statement, "RETURNING", 0);
			if (returningAt < 0) return List.of();
			projectionStart = returningAt + "RETURNING".length();
			projectionEnd = statement.length();
		}
		if (projectionStart < 0 || projectionEnd < projectionStart) return List.of();
		String projection = statement.substring(projectionStart, projectionEnd).trim();
		Map<String, String> tables = tableAliases(statement);
		List<String> result = new ArrayList<>();
		for (String item : splitProjection(projection)) {
			String expression = item.trim();
			if (expression.isEmpty()) continue;
			String wildcard = wildcardTable(expression);
			if (wildcard != null) {
				String table = wildcard.isEmpty() ? firstTable(statement) : tables.getOrDefault(wildcard, wildcard);
				List<String> known = TABLE_COLUMNS.get(table.toLowerCase(Locale.ROOT));
				if (known == null) throw new IllegalArgumentException("Cannot map Hibernate Reactive wildcard projection for table " + table);
				result.addAll(known);
				continue;
			}
			result.add(label(expression));
		}
		return List.copyOf(result);
	}

	private static final Map<String, List<String>> TABLE_COLUMNS = Map.ofEntries(
		Map.entry("users", List.of("id", "user_name", "email", "biography", "password", "is_private", "birth_date", "created_at", "profile_picture_id")),
		Map.entry("tweets", List.of("id", "user_id", "version", "content", "created_at", "media_ids")),
		Map.entry("hashtags", List.of("id", "text")),
		Map.entry("mentions", List.of("id", "user_id", "text", "tweet_id")),
		Map.entry("tweet_hashtag", List.of("tweet_id", "hashtag_id")),
		Map.entry("follows", List.of("id", "follower_id", "followed_id", "status", "created_at")),
		Map.entry("likes", List.of("id", "user_id", "likeable_id", "likeable_type", "created_at")),
		Map.entry("replies", List.of("id", "tweet_id", "user_id", "content", "created_at", "media_ids")),
		Map.entry("retweets", List.of("id", "original_tweet_id", "retweeter_id", "content", "created_at", "media_ids")),
		Map.entry("media_assets", List.of("id", "content_type", "size_bytes", "checksum", "created_at", "data", "source_media_id", "access_hash")));

	private static String firstTopLevelCommand(String sql) {
		String command = null;
		int depth = 0;
		for (int i = 0; i < sql.length();) {
			char c = sql.charAt(i);
			if (c == '\'' || c == '"') { i = skipQuoted(sql, i, c); continue; }
			if (c == '-' && i + 1 < sql.length() && sql.charAt(i + 1) == '-') { i = skipLineComment(sql, i + 2); continue; }
			if (c == '/' && i + 1 < sql.length() && sql.charAt(i + 1) == '*') { i = skipBlockComment(sql, i + 2); continue; }
			if (c == '(') { depth++; i++; continue; }
			if (c == ')') { depth--; i++; continue; }
			if (depth == 0 && Character.isLetter(c)) {
				int end = wordEnd(sql, i);
				String word = sql.substring(i, end).toUpperCase(Locale.ROOT);
				if (List.of("SELECT", "INSERT", "UPDATE", "DELETE", "MERGE").contains(word)) command = word;
				i = end;
			}
			else i++;
		}
		return command == null ? "" : command;
	}

	private static int topLevelWordIndex(String sql, String wanted) {
		return topLevelWordIndexAfter(sql, wanted, 0);
	}

	private static int topLevelWordIndexAfter(String sql, String wanted, int start) {
		int depth = 0;
		for (int i = start; i < sql.length();) {
			char c = sql.charAt(i);
			if (c == '\'' || c == '"') { i = skipQuoted(sql, i, c); continue; }
			if (c == '-' && i + 1 < sql.length() && sql.charAt(i + 1) == '-') { i = skipLineComment(sql, i + 2); continue; }
			if (c == '/' && i + 1 < sql.length() && sql.charAt(i + 1) == '*') { i = skipBlockComment(sql, i + 2); continue; }
			if (c == '(') { depth++; i++; continue; }
			if (c == ')') { depth--; i++; continue; }
			if (depth == 0 && Character.isLetter(c)) {
				int end = wordEnd(sql, i);
				if (sql.substring(i, end).equalsIgnoreCase(wanted)) return i;
				i = end;
			}
			else i++;
		}
		return -1;
	}

	private static boolean containsTopLevelWord(String sql, String wanted) {
		return topLevelWordIndex(sql, wanted) >= 0;
	}

	private static int wordEnd(String sql, int start) {
		int end = start + 1;
		while (end < sql.length() && (Character.isLetterOrDigit(sql.charAt(end)) || sql.charAt(end) == '_')) end++;
		return end;
	}

	private static int skipQuoted(String sql, int start, char quote) {
		for (int i = start + 1; i < sql.length(); i++) {
			if (sql.charAt(i) == quote) {
				if (i + 1 < sql.length() && sql.charAt(i + 1) == quote) i++;
				else return i + 1;
			}
		}
		return sql.length();
	}

	private static int skipLineComment(String sql, int start) {
		int end = sql.indexOf('\n', start);
		return end < 0 ? sql.length() : end + 1;
	}

	private static int skipBlockComment(String sql, int start) {
		int end = sql.indexOf("*/", start);
		return end < 0 ? sql.length() : end + 2;
	}

	private static List<String> splitProjection(String sql) {
		List<String> items = new ArrayList<>();
		int depth = 0, start = 0;
		for (int i = 0; i < sql.length();) {
			char c = sql.charAt(i);
			if (c == '\'' || c == '"') { i = skipQuoted(sql, i, c); continue; }
			if (c == '(') depth++;
			else if (c == ')') depth--;
			else if (c == ',' && depth == 0) { items.add(sql.substring(start, i)); start = i + 1; }
			i++;
		}
		items.add(sql.substring(start));
		return items;
	}

	private static String wildcardTable(String expression) {
		String trimmed = expression.trim();
		if (trimmed.equals("*")) return "";
		Matcher matcher = Pattern.compile("(?i)^(?:\"((?:\"\"|[^\"])*)\"|([a-z_][a-z0-9_]*))\\.\\*$").matcher(trimmed);
		if (!matcher.matches()) return null;
		return normalizeIdentifier(matcher.group(1) != null ? matcher.group(1) : matcher.group(2));
	}

	private static String firstTable(String sql) {
		Matcher matcher = Pattern.compile("(?i)\\bFROM\\s+(?:\"((?:\"\"|[^\"])*)\"|([a-z_][a-z0-9_]*))").matcher(sql);
		if (!matcher.find()) throw new IllegalArgumentException("Cannot resolve wildcard projection's FROM table");
		return normalizeIdentifier(matcher.group(1) != null ? matcher.group(1) : matcher.group(2));
	}

	private static Map<String, String> tableAliases(String sql) {
		Map<String, String> result = new java.util.HashMap<>();
		Matcher matcher = Pattern.compile("(?i)\\b(?:FROM|JOIN)\\s+(?:\"((?:\"\"|[^\"])*)\"|([a-z_][a-z0-9_]*))(?:\\s+(?:AS\\s+)?(?:\"((?:\"\"|[^\"])*)\"|([a-z_][a-z0-9_]*)))?").matcher(sql);
		while (matcher.find()) {
			String table = normalizeIdentifier(matcher.group(1) != null ? matcher.group(1) : matcher.group(2));
			result.put(table, table);
			String alias = matcher.group(3) != null ? matcher.group(3) : matcher.group(4);
			if (alias != null && !List.of("WHERE", "JOIN", "LEFT", "RIGHT", "INNER", "OUTER", "ORDER", "LIMIT", "OFFSET", "ON", "GROUP", "CROSS").contains(alias.toUpperCase(Locale.ROOT))) {
				result.put(normalizeIdentifier(alias), table);
			}
		}
		return result;
	}

	private static String normalizeIdentifier(String identifier) {
		return identifier.replace("\"\"", "\"").toLowerCase(Locale.ROOT);
	}

	private static String label(String expression) {
		Matcher as = Pattern.compile("(?is)^.*?\\s+AS\\s+(?:\"((?:\"\"|[^\"])*)\"|([a-z_][a-z0-9_]*))\\s*$").matcher(expression);
		if (as.matches()) return as.group(1) != null ? as.group(1).replace("\"\"", "\"") : as.group(2).toLowerCase(Locale.ROOT);
		String trimmed = expression.trim();
		Matcher simple = Pattern.compile("(?i)^(?:(?:\"((?:\"\"|[^\"])*)\"|([a-z_][a-z0-9_]*))\\.)?(?:\"((?:\"\"|[^\"])*)\"|([a-z_][a-z0-9_]*))$").matcher(trimmed);
		if (simple.matches()) {
			String column = simple.group(3) != null ? simple.group(3).replace("\"\"", "\"") : simple.group(4);
			return simple.group(3) != null ? column : column.toLowerCase(Locale.ROOT);
		}
		Matcher function = Pattern.compile("(?is)^([a-z_][a-z0-9_]*)\\s*\\(.*\\)$").matcher(trimmed);
		if (function.matches()) return function.group(1).toLowerCase(Locale.ROOT);
		throw new IllegalArgumentException("Native SQL projection requires an explicit AS alias: " + trimmed);
	}

	record BoundSql(String sql, List<Parameter> parameters) {}
}
