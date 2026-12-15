# AegisLocal + Android emülatörü (API 34), başsız. Yalnızca Linux x86_64 + KVM. ADR 0036.
#
#   docker build -t aegis-local -f docker/Dockerfile .
#   docker run --rm --device /dev/kvm -v "$PWD:/work" aegis-local \
#     run --platform android --artifact app-debug.apk --mode quick
#
# İmaj Android SDK paketlerini içerir. İndirerek Android SDK lisansını kabul etmiş olursunuz; lisans yeniden
# dağıtıma izin vermez, bu yüzden hazır imaj yayımlanmaz: kendiniz derleyin ve herkese açık bir depoya koymayın.
FROM python:3.12-slim-bookworm

# cmdline-tools 12.0: `sdkmanager`'ın kendisi; yeni sürümler onu Android CLI'a yönlendiriyor (docs/dev-setup-android.md).
ARG CMDLINE_TOOLS=11076708
ARG CMDLINE_TOOLS_SHA1=d313adb7aedccf6cf0cfca51ec180f0059f5f8f8
ARG API=34

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      openjdk-17-jre-headless ca-certificates curl unzip procps \
      libpulse0 libnss3 libnspr4 libdbus-1-3 libglib2.0-0 libgl1 libx11-6 libx11-xcb1 libxcb1 libxcomposite1 \
      libxcursor1 libxdamage1 libxext6 libxi6 libxkbfile1 libxrandr2 libxtst6 libsm6 libice6 \
 && rm -rf /var/lib/apt/lists/*

ENV ANDROID_HOME=/opt/android-sdk \
    ANDROID_AVD_HOME=/opt/android-avd \
    PYTHONUTF8=1 \
    UV_PROJECT_ENVIRONMENT=/opt/aegis \
    UV_PYTHON_DOWNLOADS=never \
    AEGIS_PLATFORM__ANDROID__AVD_NAME=aegis${API} \
    AEGIS_PLATFORM__ANDROID__HEADLESS=true \
    AEGIS_PLATFORM__ANDROID__BOOT_TIMEOUT_S=300
ENV PATH=/opt/aegis/bin:$ANDROID_HOME/platform-tools:$ANDROID_HOME/emulator:$PATH

RUN curl -fsSL --retry 5 -o /tmp/tools.zip \
      "https://dl.google.com/android/repository/commandlinetools-linux-${CMDLINE_TOOLS}_latest.zip" \
 && echo "${CMDLINE_TOOLS_SHA1}  /tmp/tools.zip" | sha1sum -c - \
 && mkdir -p "$ANDROID_HOME/cmdline-tools" "$ANDROID_AVD_HOME" \
 && unzip -q /tmp/tools.zip -d "$ANDROID_HOME/cmdline-tools" \
 && mv "$ANDROID_HOME/cmdline-tools/cmdline-tools" "$ANDROID_HOME/cmdline-tools/latest" \
 && rm /tmp/tools.zip
COPY docker/android.sh /tmp/android.sh
RUN bash /tmp/android.sh "$API" && rm /tmp/android.sh

# Uygulama katmanı en sonda: kod değişince SDK yeniden inmez.
COPY --from=ghcr.io/astral-sh/uv:0.13.15 /uv /usr/local/bin/uv
WORKDIR /src
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src src
COPY config config
COPY payloads payloads
RUN uv sync --locked --no-editable --no-cache --extra android --extra network && rm -rf /src

COPY docker/entrypoint.sh /usr/local/bin/aegis-entrypoint
RUN chmod +x /usr/local/bin/aegis-entrypoint
WORKDIR /work
ENTRYPOINT ["/usr/local/bin/aegis-entrypoint"]
CMD ["--help"]
