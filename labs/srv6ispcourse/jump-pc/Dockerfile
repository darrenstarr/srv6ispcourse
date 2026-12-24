# srv6ispcourse jump PC - Debian 12 with SSH server and network tools
FROM debian:12
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
      openssh-server openssh-client sshpass sudo iproute2 iputils-ping \
      tcpdump curl vim-tiny less procps ca-certificates python3 jq \
      netcat-openbsd rsyslog rsyslog-gnutls lldpd && rm -rf /var/lib/apt/lists/*
RUN useradd -m -u 1001 -s /bin/bash cave \
    && echo 'cave:Minions12345' | chpasswd \
    && echo 'cave ALL=(ALL) NOPASSWD:ALL' > /etc/sudoers.d/cave \
    && mkdir -p /home/cave/.ssh /run/sshd \
    && ssh-keygen -A \
    && sed -i 's/^#\?PasswordAuthentication.*/PasswordAuthentication yes/' /etc/ssh/sshd_config \
    && sed -i 's/^#\?PubkeyAuthentication.*/PubkeyAuthentication yes/' /etc/ssh/sshd_config \
    && sed -i 's/^#\?PermitRootLogin.*/PermitRootLogin no/' /etc/ssh/sshd_config
COPY authorized_keys /home/cave/.ssh/authorized_keys
COPY ssh_config /etc/ssh/ssh_config.d/20-srv6lab.conf
COPY rsyslog.conf /etc/rsyslog.conf
COPY entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chown -R cave:cave /home/cave \
    && chmod 700 /home/cave/.ssh \
    && chmod 600 /home/cave/.ssh/authorized_keys \
    && chown root:root /etc/ssh/ssh_config.d/20-srv6lab.conf \
    && chmod 644 /etc/ssh/ssh_config.d/20-srv6lab.conf \
    && chown root:root /etc/rsyslog.conf \
    && chmod 644 /etc/rsyslog.conf \
    && mkdir -p /var/spool/rsyslog \
    && chmod +x /usr/local/bin/entrypoint.sh
EXPOSE 22
CMD ["/usr/local/bin/entrypoint.sh"]
