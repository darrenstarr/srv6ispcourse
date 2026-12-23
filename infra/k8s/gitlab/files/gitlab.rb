external_url 'https://127.0.0.1:8443'

# HTTPS only; the image's nginx terminates TLS with the lab CA cert.
nginx['listen_port'] = 8443
nginx['listen_https'] = true
nginx['redirect_http_to_https'] = false
nginx['ssl_certificate'] = '/etc/gitlab-ssl/gitlab.crt'
nginx['ssl_certificate_key'] = '/etc/gitlab-ssl/gitlab.key'
nginx['ssl_protocols'] = 'TLSv1.2 TLSv1.3'
nginx['ssl_ciphers'] = 'ECDHE-RSA-AES256-GCM-SHA384:ECDHE-RSA-AES128-GCM-SHA256'

# Keep the GitLab time zone aligned with the lab.
gitlab_rails['time_zone'] = 'Europe/Oslo'

# The lab already has a dedicated Prometheus/SNMP stack; the bundled
# GitLab Prometheus/Alertmanager cannot watch cluster nodes without an
# extra ClusterRole and only adds local listeners/errors.
prometheus_monitoring['enable'] = false
