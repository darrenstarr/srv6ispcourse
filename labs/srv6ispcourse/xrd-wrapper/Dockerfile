# Thin wrapper around the Cisco XRd control-plane image.
# Adds a boot delay (XR_BOOT_DELAY seconds) before handing over to the
# original init, so a large lab can create all containers and links quickly
# without 36 XRd instances booting at once and saturating the host.
FROM sbezverk/xrd-control-plane:27.1.1.20I
COPY xrd-delayed-init.sh /usr/local/sbin/xrd-delayed-init.sh
RUN chmod +x /usr/local/sbin/xrd-delayed-init.sh
ENTRYPOINT ["/usr/local/sbin/xrd-delayed-init.sh"]
