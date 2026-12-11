# Extract one CSV row from a Prometheus text exposition per lib/prom_metrics.tsv.
#
#   awk -F'\t' -v mode=header -f prom_extract.awk prom_metrics.tsv            -> CSV header
#   awk -F'\t' -v mode=row    -f prom_extract.awk prom_metrics.tsv snapshot   -> one CSV row
#
# Semantics: values of all series matching `metric` (and the optional literal label matcher) are
# summed. A metric with NO matching series yields an EMPTY cell (unavailable), never 0.
# Portable awk only (BSD awk on macOS, mawk, gawk): no gensub, no length(array).
function trim_cr(s) { sub(/\r$/, "", s); return s }

# every ";"-separated literal must appear as {literal or ,literal (so arm= never matches farm=)
function labels_match(line, spec,    parts, k, m, ok) {
    m = split(spec, parts, ";")
    for (k = 1; k <= m; k++) {
        if (index(line, "{" parts[k]) == 0 && index(line, "," parts[k]) == 0) return 0
    }
    return 1
}

FNR == NR {
    if ($0 ~ /^#/ || $1 == "column") next
    n++
    col[n] = $1; met[n] = $2; lab[n] = trim_cr($3)
    next
}

mode == "row" {
    line = $0
    if (line ~ /^#/ || line == "") next
    # metric name = leading token up to '{' or whitespace
    name = line
    sub(/[{ \t].*$/, "", name)
    for (i = 1; i <= n; i++) {
        if (name != met[i]) continue
        if (lab[i] != "" && !labels_match(line, lab[i])) continue
        v = line
        sub(/^[^ \t]*([{][^}]*[}])?[ \t]+/, "", v)   # drop name{labels} and spaces
        sub(/[ \t].*$/, "", v)                       # drop an optional trailing timestamp
        if (v == "NaN" || v == "+Inf" || v == "-Inf") continue
        sum[i] += v + 0
        seen[i] = 1
    }
}

END {
    if (mode == "header") {
        out = ""
        for (i = 1; i <= n; i++) out = out (i > 1 ? "," : "") col[i]
        print out
    } else {
        out = ""
        for (i = 1; i <= n; i++) {
            cell = seen[i] ? sprintf("%.15g", sum[i]) : ""
            out = out (i > 1 ? "," : "") cell
        }
        print out
    }
}
