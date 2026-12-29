#!/usr/bin/env bash
# Bir uygulamayı emülatörde koşar: kos.sh <uygulama> <cevrimdisi|cevrimici> <apk>. Kayıt: kosu/<uygulama>-<biçim>
# Emülatör süreci koşu sırasında ölürse, diğer çizim yoluyla bir kez daha denenir (ADR 0078).
set -uo pipefail
bicim="$2"
apk="$3"
ad="$1-$bicim"
ek=()
if [ "$bicim" = cevrimici ]; then ek=(--enable-proxy); fi

kos() {
  mkdir -p "kosu/$ad"
  uv run aegis run -p android -a "$apk" -c "scripts/ci/gercek/$bicim.yaml" \
    -d "$GERCEK_SURE" --mode standard "${ek[@]}" --seed 1 --fail-on none --format html --out "kosu/$ad"
  echo $? > "kosu/$ad/cikis_kodu"
}

kos
if pgrep -f qemu-system > /dev/null; then exit 0; fi

echo "::warning::$1: emülatör koşu sırasında kapandı, swangle_indirect ile yeniden deneniyor"
EMULATOR_GPU=swangle_indirect bash scripts/ci/emulator.sh || exit 0  # ilk koşunun kaydı kalır
bash scripts/ci/speed.sh
if [ "$bicim" = cevrimdisi ]; then bash scripts/ci/gercek/agi_kapat.sh || exit 1; fi
mv "kosu/$ad" "$RUNNER_TEMP/ilk"
kos
if ! pgrep -f qemu-system > /dev/null; then  # iki yolda da çöktü: ilk koşunun kaydı geri konur
  rm -rf "kosu/${ad:?}"
  mv "$RUNNER_TEMP/ilk" "kosu/$ad"
fi
