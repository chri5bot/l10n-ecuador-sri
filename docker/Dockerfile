FROM odoo:19.0
USER root
COPY core /tmp/sri-ec-core
# Debian ships cryptography without a RECORD file, hence --ignore-installed. The core needs
# cryptography>=42, which breaks the image's old pyOpenSSL, so both are upgraded together.
# lxml stays below 5.2 because Odoo imports lxml.html.clean, split out afterwards.
RUN pip3 install --no-cache-dir --break-system-packages --ignore-installed \
        cryptography pyopenssl "lxml<5.2" coverage /tmp/sri-ec-core \
    && rm -rf /tmp/sri-ec-core
# OCA payroll 19.0 (LGPL-3). Pin only; do not vendor into l10n_ec_payroll.
# SHA 58f8a39799383ef98d50097f81f4abcc6dd03782 (19.0 tip as of 2026-10-05)
# https://github.com/OCA/payroll/commit/58f8a39799383ef98d50097f81f4abcc6dd03782
ADD https://github.com/OCA/payroll/archive/58f8a39799383ef98d50097f81f4abcc6dd03782.tar.gz \
    /tmp/oca-payroll.tar.gz
RUN mkdir -p /opt/oca \
    && tar -xzf /tmp/oca-payroll.tar.gz -C /opt/oca \
    && mv /opt/oca/payroll-58f8a39799383ef98d50097f81f4abcc6dd03782 /opt/oca/payroll \
    && rm /tmp/oca-payroll.tar.gz \
    && test -f /opt/oca/payroll/payroll/__manifest__.py
# Odoo's browser tours (l10n_ec_sri_pos) need Chrome and websocket-client; without them
# HttpCase tours are skipped, not failed.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates wget \
    && wget -q -O /tmp/chrome.deb https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb \
    && apt-get install -y --no-install-recommends /tmp/chrome.deb \
    && pip3 install --no-cache-dir --break-system-packages websocket-client \
    && rm -rf /tmp/chrome.deb /var/lib/apt/lists/*
USER odoo
