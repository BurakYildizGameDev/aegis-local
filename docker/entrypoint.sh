#!/usr/bin/env bash
# `docker run … aegis-local <aegis komutu>`. Emülatörü komutun kendisi başlatır, açılışını bekler ve kapatır
# (AEGIS_PLATFORM__ANDROID__AVD_NAME). Burada yalnızca KVM denetimi, sinyal iletimi ve dosya sahipliği var.
set -uo pipefail

case "${1:-}" in bash | sh) exec "$@" ;; esac

needs_device() {
  case "${1:-}" in
    run | replay | minimize) ! printf '%s\n' "$@" | grep -qxE -- 'fake|--platform=fake|--help' ;;
    *) false ;;
  esac
}
if needs_device "$@" && [ ! -w /dev/kvm ]; then
  echo "hata: /dev/kvm yok ya da yazılamıyor; emülatör onsuz çalışmaz." >&2
  echo "  docker run --device /dev/kvm …   (bilgisayarda KVM açık olmalı: ls -l /dev/kvm)" >&2
  exit 4
fi

# İş denetimi (-m) olmadan kabuk, arka plandaki süreçte SIGINT'i yok saydırır ve koşu durdurulamaz.
set -m
aegis "$@" &
pid=$!
# `docker stop` yalnızca bu betiğe ulaşır: koşu düzgün kapansın, rapor yazılsın.
trap 'kill -INT "$pid" 2>/dev/null' INT TERM
while true; do
  wait "$pid"
  code=$?
  kill -0 "$pid" 2>/dev/null || break
done
# Raporlar bağlanan klasörün sahibine ait olsun, root'a değil.
[ -d /work/reports ] && chown -R --reference=/work /work/reports 2>/dev/null
exit "$code"
