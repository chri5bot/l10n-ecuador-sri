FROM odoo:19.0
USER root
COPY core /tmp/sri-ec-core
# Debian ships cryptography without a RECORD file, hence --ignore-installed. The core needs
# cryptography>=42, which breaks the image's old pyOpenSSL, so both are upgraded together.
# lxml stays below 5.2 because Odoo imports lxml.html.clean, split out afterwards.
RUN pip3 install --no-cache-dir --break-system-packages --ignore-installed \
        cryptography pyopenssl "lxml<5.2" coverage /tmp/sri-ec-core \
    && rm -rf /tmp/sri-ec-core
# Odoo's browser tours (l10n_ec_sri_pos) need Chrome and websocket-client; without them
# HttpCase tours are skipped, not failed.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates wget \
    && wget -q -O /tmp/chrome.deb https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb \
    && apt-get install -y --no-install-recommends /tmp/chrome.deb \
    && pip3 install --no-cache-dir --break-system-packages websocket-client \
    && rm -rf /tmp/chrome.deb /var/lib/apt/lists/*
USER odoo
