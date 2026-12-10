FROM odoo:16.0
USER root
COPY core /tmp/sri-ec-core
# cryptography>=42 breaks the image's old pyOpenSSL, so both are upgraded in one pip run.
# lxml stays below 5.2 because Odoo 16 imports lxml.html.clean, split out afterwards.
RUN pip3 install --no-cache-dir --ignore-installed cryptography pyopenssl "lxml<5.2" \
        coverage /tmp/sri-ec-core \
    && rm -rf /tmp/sri-ec-core
USER odoo
