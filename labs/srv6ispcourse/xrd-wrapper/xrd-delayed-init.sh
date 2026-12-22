#!/bin/sh
# Wait for the configured stagger delay, then start the real XRd init.
if [ -n "$XR_BOOT_DELAY" ] && [ "$XR_BOOT_DELAY" != "0" ]; then
    echo "xrd-delayed-init: sleeping ${XR_BOOT_DELAY}s before XRd start"
    sleep "$XR_BOOT_DELAY"
fi
exec /usr/local/sbin/init "$@"
