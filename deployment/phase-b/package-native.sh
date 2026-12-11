#!/usr/bin/env bash
# Called inside the pinned JDK build stage. Each bundle contains an application start command and its effective tree.
set -euo pipefail
role=${1:?supply a role}
host=${2:?supply a native host}
out=${3:?supply a fresh output path}
case "$role" in gateway|user|tweet|interaction) ;; *) exit 2 ;; esac
case "$host" in
  spring-jpa|entity-manager|hibernate-session) stack=async ;;
  spring-r2dbc|jooq|hibernate-stage|hibernate-mutiny|quarkus-pgpool|micronaut) stack=reactive ;;
  *) echo "Unknown whole-service host $host" >&2; exit 2 ;;
esac
test ! -e "$out"
module="/src/backend/$stack/$role-service"
wrapper="$module/mvnw"
if [[ $role != gateway ]]; then
  case "$host" in
    hibernate-stage|hibernate-mutiny|quarkus-pgpool|micronaut)
      provider=$host
      if [[ $provider == quarkus-pgpool ]]; then provider=quarkus; fi
      TWEEBYTE_PHASE_B=1 /src/backend/reactive/package-provider.sh "$role" "$provider" "$out"
      exit ;;
  esac
fi
profiles=()
if [[ $role != gateway ]]; then profiles=(-Pphase-b); fi
if [[ $host == jooq && $role != gateway ]]; then profiles=(-Pphase-b,jooq); fi
mkdir "$out"
"$wrapper" -B -ntp -f "$module/pom.xml" "${profiles[@]}" -DskipTests -Dproject.build.outputTimestamp=2024-01-01T00:00:00Z clean package dependency:tree \
  -Dscope=runtime -DoutputType=json "-DoutputFile=$out/runtime-tree.json"
jars=("$module"/target/*.jar)
[[ ${#jars[@]} == 1 && -f ${jars[0]} ]]
cp "${jars[0]}" "$out/app.jar"
cat > "$out/start" <<'SH'
#!/bin/sh
set -eu
cd "$(dirname "$0")"
exec java -jar app.jar "$@"
SH
chmod 755 "$out/start"
