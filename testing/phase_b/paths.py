"""Index application and provider persistence call sites by source location. Dynamic dispatch still needs a live trace."""
from bisect import bisect_right
from collections import defaultdict
import csv
import re
import sys

from catalog import ROOT

# Include application-owned raw clients and schedulers even where there is no Spring repository.
FIELD = re.compile(r"\b(?:private|protected|public)\s+(?:final\s+)?(?:[\w.]*?(?:Repository|EntityManager|DatabaseClient|"
                   r"JdbcTemplate|UserStore|MediaAssetStore|TweetStore|HashtagStore|MentionStore|FollowStore|LikeStore|ReplyStore|RetweetStore|"
                   r"TweetAccess|InteractionAccess|IndexedCandidateRows|R2dbcEntityTemplate|ConnectionFactory|SessionFactory|SqlConnection|DSLContext|ShelfDatabase|"
                   r"ShelfStore|TweetSearch|TweetCandidates|Pool))\s+(\w+)\s*[;=]")
CALL = re.compile(r"\b(?:this\.)?(\w+)\s*\.\s*(\w+)\s*\(")
METHOD_REFERENCE = re.compile(r"\b(?:this\.)?(\w+)\s*::\s*(\w+)\b")
RAW = re.compile(r"\b(createNativeQuery|createMutationQuery|createSelectionQuery|createStatement|createQuery|"
                 r"preparedQuery|executeBatch|inConnectionMany|inConnection|createSqlQuery|nativeQuery|createNativeMutationQuery)\s*\(")
ORM_IMPORT = re.compile(r"\bimport\s+(?:jakarta\.persistence|org\.hibernate|io\.quarkus\.hibernate)\.")
ENTITY_CALL = re.compile(r"(?:\.|::)\s*(find|fetch|persistAll|persist|flush|refresh|merge|remove|getReference|"
                         r"createMutationQuery|createSelectionQuery|createQuery)\b(?=\s*[(),;])")
MARKER = re.compile(r"@(?:Query|Modifying|Scheduled|Transactional|Fallback)\b|\b(?:onErrorResume|scheduleAtFixedRate|scheduleWithFixedDelay|interval)\s*\(")
LITERALS = re.compile(r'/\*.*?\*/|//[^\n]*|"""[\s\S]*?"""|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', re.S)
PRODUCTION_SOURCES = {"main", "codec", "hibernate", "jooq", "micronaut", "phase-b", "shared", "vertx4", "vertx5"}


def matches(path):
    source = path.read_text()
    code = LITERALS.sub(lambda m: "".join("\n" if c == "\n" else " " for c in m.group()), source)
    fields = set(FIELD.findall(code))
    orm = ORM_IMPORT.search(code)
    line_starts = [0, *(m.end() for m in re.finditer("\n", code))]
    calls = defaultdict(list)
    for pattern, separator in ((CALL, "."), (METHOD_REFERENCE, "::")):
        for match in pattern.finditer(code):
            field, method = match.groups()
            if field in fields:
                calls[bisect_right(line_starts, match.start(2))].append(field + separator + method)
    for number, line in enumerate(code.splitlines(), 1):
        for call in calls.get(number, ()):
            yield number, "persistence-field", call
        for m in RAW.finditer(line):
            if not orm or m.group(1) not in {"createMutationQuery", "createSelectionQuery", "createQuery"}:
                yield number, "raw-provider", m.group(1)
        if orm:
            for m in ENTITY_CALL.finditer(line):
                yield number, "entity-api-candidate", m.group(1)
        for m in MARKER.finditer(line):
            yield number, "query/transaction/job/fallback", m.group().rstrip("(").strip()
        if re.search(r"\bextends\s+(?:\w*Repository|.*(?:CrudRepository|JpaRepository))\s*<", line):
            yield number, "repository-interface", path.stem


def write(writer):
    writer.writerow(("service", "source_stack", "kind", "call", "path", "line"))
    for path in sorted((ROOT / "backend").rglob("src/*/java/**/*.java")):
        relative = path.relative_to(ROOT)
        pieces = relative.parts
        if "target" in pieces or pieces[pieces.index("src") + 1] not in PRODUCTION_SOURCES:
            continue
        if pieces[1] in ("reactive", "async", "micronaut"):
            stack, service = pieces[1:3]
        else:
            stack, service = ("collections" if pieces[1].startswith("collections-") else "shared"), pieces[1]
        for line, kind, call in matches(path):
            writer.writerow((service, stack, kind, call, relative.as_posix(), line))


if __name__ == "__main__":
    write(csv.writer(sys.stdout))
