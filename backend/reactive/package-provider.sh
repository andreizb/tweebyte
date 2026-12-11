#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 3 ]]; then
  echo 'Usage: package-provider.sh <user|tweet|interaction> <quarkus|micronaut|hibernate-stage|hibernate-mutiny> <output>' >&2
  exit 2
fi

service="$1"
provider="$2"
out="$3"
case "$service" in
  user) artifact=userservice; application=ro.tweebyte.userservice.UserServiceApplication ;;
  tweet) artifact=tweet-service; application=ro.tweebyte.tweetservice.TweetServiceApplication ;;
  interaction) artifact=interaction-service; application=ro.tweebyte.interactionservice.InteractionServiceApplication ;;
  *) echo 'Unknown reactive service' >&2; exit 2 ;;
esac
case "$provider" in
  quarkus) ;;
  micronaut) engine=micronaut-persistence; profile=micronaut ;;
  hibernate-stage|hibernate-mutiny) engine=hibernate-persistence; profile=hibernate-reactive ;;
  *) echo 'Unknown persistence provider' >&2; exit 2 ;;
esac

root="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
wrapper="$root/$service-service/mvnw"
if [[ -e "$out" ]]; then
  echo 'Output path must not exist' >&2
  exit 2
fi
mkdir -p -- "$(dirname "$out")"
out="$(cd "$(dirname "$out")" && pwd)/$(basename "$out")"

maven() {
  local module="$1"
  shift
  local alignment=()
  if [[ ${TWEEBYTE_PHASE_B:-0} == 1 && ( $module == "$service-service" || $module == quarkus-persistence ) ]]; then
    alignment=(-Pphase-b)
  fi
  if [[ ${TWEEBYTE_PHASE_B:-0} == 1 ]]; then alignment+=(-Dproject.build.outputTimestamp=2024-01-01T00:00:00Z); fi
  "$wrapper" "${alignment[@]}" -B -ntp -f "$root/$module/pom.xml" -DskipTests "$@"
}

maven sql-provider-spi install
maven sql-provider-spring install
if [[ "$provider" == quarkus ]]; then
  maven "$service-service" -Psql-provider -Dspring-boot.repackage.skip=true clean package install:install
  maven quarkus-persistence -Pspring-service "-Dtweebyte.service.artifact=$artifact" \
    -Dquarkus.package.main-class=tweebyte-spring-service clean package quarkus:build
  mv -- "$root/quarkus-persistence/target/quarkus-app" "$out"
  printf '#!/bin/sh\ndir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd) || exit\nexec java -Dtweebyte.spring.application-class=%s -jar "$dir/quarkus-run.jar" "$@"\n' \
    "$application" > "$out/start"
else
  maven "$engine" install
  maven "$service-service" "-Psql-provider,$profile" -Dspring-boot.repackage.skip=true clean package \
    dependency:copy-dependencies -DincludeScope=runtime "-DoutputDirectory=$out/lib"
  jars=("$root/$service-service/target/"*.jar)
  if [[ ${#jars[@]} != 1 || ! -f "${jars[0]}" ]]; then
    echo 'Expected one packaged service JAR' >&2
    exit 1
  fi
  mv -- "${jars[0]}" "$out/app.jar"
  printf '#!/bin/sh\ndir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd) || exit\nexec java -cp "$dir/app.jar:$dir/lib/*" %s "$@"\n' \
    "$application" > "$out/start"
fi
if [[ ${TWEEBYTE_PHASE_B:-0} == 1 ]]; then
  if [[ $provider == quarkus ]]; then
    maven quarkus-persistence -Pspring-service "-Dtweebyte.service.artifact=$artifact" dependency:tree \
      -Dscope=runtime -DoutputType=json "-DoutputFile=$out/runtime-tree.json"
  else
    maven "$service-service" "-Psql-provider,$profile" dependency:tree \
      -Dscope=runtime -DoutputType=json "-DoutputFile=$out/runtime-tree.json"
  fi
fi
chmod 755 "$out/start"
