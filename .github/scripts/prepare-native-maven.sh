#!/usr/bin/env bash
# Install the released distribution in the native containers' shared Maven Wrapper cache.
set -euo pipefail
cache=${1:?supply the native Maven cache directory}
version=3.9.16
archive="apache-maven-$version-bin.tar.gz"
central="https://repo.maven.apache.org/maven2/org/apache/maven/apache-maven/$version"
distribution="$central/apache-maven-$version-bin.zip"
sha512=831a8591fe20c8243b1dbe7d71e3244f31d1665b0804b2e825e38cbbe5ce0cafb8338851f90780735568773e0a6cd07bbec107cda0b896b008b861075358b6f6
root=$(cd "$(dirname "$0")/../.." && pwd)
for properties in "$root"/backend/{async,reactive}/*-service/.mvn/wrapper/maven-wrapper.properties \
                  "$root"/testing/functional-equivalence/.mvn/wrapper/maven-wrapper.properties; do
  if ! grep -Fxq "distributionUrl=$distribution" "$properties"; then
    echo "Native Maven distribution differs from $properties" >&2
    exit 1
  fi
done

# Wrapper 3.3.4 keys its cache by the Java string hash of the configured ZIP URL,
# including when the minimal JDK image actually uses the tar.gz distribution.
key=$(python3 - "$distribution" <<'PY'
import sys
value = 0
for byte in sys.argv[1].encode("ascii"):
    value = (31 * value + byte) & 0xffffffff
print(f"{value:x}")
PY
)
parent="$cache/wrapper/dists/apache-maven-$version"
mkdir -p "$parent"
stage=$(mktemp -d "$parent/.prepare.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
downloaded=false
for origin in "https://dlcdn.apache.org/maven/maven-3/$version/binaries" \
              "https://archive.apache.org/dist/maven/maven-3/$version/binaries" "$central"; do
  if curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
      --connect-timeout 10 --max-time 60 --retry 1 --output "$stage/$archive" "$origin/$archive"; then
    downloaded=true
    break
  fi
done
if [[ $downloaded != true ]]; then
  echo "Unable to download $archive from the Apache distribution servers" >&2
  exit 1
fi
(cd "$stage" && printf '%s  %s\n' "$sha512" "$archive" | shasum -a 512 --check)
tar -xzf "$stage/$archive" -C "$stage"
expected="$stage/apache-maven-$version"
test -x "$expected/bin/mvn"
printf '%s\n' "$central/$archive" > "$expected/mvnw.url"
python3 - "$expected" "$parent/$key" <<'PY'
import errno
import os
import subprocess
import sys
source, target = sys.argv[1:]
try:
    os.rename(source, target)
except OSError as exc:
    if exc.errno not in (errno.EEXIST, errno.ENOTEMPTY):
        raise
    subprocess.run(["diff", "-qr", "-x", "mvnw.url", source, target], check=True)
PY
test -x "$parent/$key/bin/mvn"
