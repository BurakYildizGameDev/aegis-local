#!/usr/bin/env bash
# Docker imajını derler ve docs/ornekler/github-actions.yml'deki komutla gerçek bir koşu yapar (ADR 0036).
set -euo pipefail
APK=test-targets/android/AegisTarget/app/build/outputs/apk/debug/app-debug.apk
started=$SECONDS
fail() { echo "BAŞARISIZ: $*" >&2; exit 1; }

echo 'KERNEL=="kvm", GROUP="kvm", MODE="0666", OPTIONS+="static_node=kvm"' | sudo tee /etc/udev/rules.d/99-kvm4all.rules
sudo udevadm control --reload-rules
sudo udevadm trigger --name-match=kvm
df -h /
docker build -t aegis-local -f docker/Dockerfile .
echo "imaj: $((SECONDS - started)) sn, $(docker image inspect -f '{{.Size}}' aegis-local | numfmt --to=iec)"
df -h /

docker run --rm aegis-local --version
code=0; docker run --rm aegis-local run -p android -a yok.apk || code=$?
[ "$code" = 4 ] || fail "KVM yokken çıkış 4 beklenirdi, $code geldi"

new_dir() { mkdir -p "docker-deneme/$1"; cp "$APK" test-targets/android/AegisTarget/aegis_setup_flows.yaml "docker-deneme/$1/"; }
ARGS=(--device /dev/kvm -e AEGIS_TARGET_EMAIL -e AEGIS_TARGET_PASSWORD)
COMMAND=(run --platform android --artifact app-debug.apk --config aegis_setup_flows.yaml --mode quick
  --fail-on high --format html,sarif,junit)

echo "== koşu"
new_dir kosu
code=0; docker run --rm "${ARGS[@]}" -v "$PWD/docker-deneme/kosu:/work" aegis-local "${COMMAND[@]}" || code=$?
echo "çıkış $code; temiz makineden ilk rapora $((SECONDS - started)) sn"
[ "$code" = 1 ] || fail "AegisTarget'ta yüksek bulgu var: çıkış 1 beklenirdi"
run=$(echo docker-deneme/kosu/reports/*/)
for file in report.html report.json report.sarif junit.xml; do [ -s "$run$file" ] || fail "$file yok"; done
grep -q '<failure' "$run/junit.xml" || fail "junit.xml'de hata yok"
! grep -q '<error' "$run/junit.xml" || fail "koşu yarıda kalmış"
[ "$(stat -c %u "$run/report.html")" = "$(id -u)" ] || fail "rapor root'a ait"
jq -e '.summary.actions > 20 and .summary.screens_discovered > 2' "$run/report.json" || fail "koşu ilerlememiş"

echo "== docker stop: koşu düzgün kapanmalı"
new_dir durdur
docker run -d --name durdur "${ARGS[@]}" -v "$PWD/docker-deneme/durdur:/work" aegis-local "${COMMAND[@]}" --duration 900
timeout 600 bash -c 'until grep -qs action_planned docker-deneme/durdur/reports/*/events.jsonl; do sleep 3; done' \
  || { docker logs durdur; fail "koşu başlamadı"; }
docker stop --time 120 durdur
docker logs durdur
[ "$(docker inspect -f '{{.State.ExitCode}}' durdur)" = 130 ] || fail "çıkış 130 beklenirdi"
[ "$(jq -r .run.reason docker-deneme/durdur/reports/*/report.json)" = interrupted ] || fail "rapor yazılmamış"
docker rm durdur >/dev/null
echo "tamam"
