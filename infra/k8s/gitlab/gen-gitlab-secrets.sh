#!/usr/bin/env bash
# Create the out-of-band initial root password for GitLab.
#
# The password is stored only on bob at /home/cave/gitlab-root-password
# (mode 600) and in the Kubernetes Secret `gitlab-initial-root`. It is read by
# the GitLab container as GITLAB_ROOT_PASSWORD on first boot; changing it later
# does not change an existing root account (use gitlab-rake
# "gitlab:password:reset[root]" for that). Never commit the password.
#
# Run on bob as cave (namespace gitlab must exist):
#   bash gen-gitlab-secrets.sh
set -euo pipefail

PASSWORD_FILE=/home/cave/gitlab-root-password
NAMESPACE=gitlab

if [ ! -s "$PASSWORD_FILE" ]; then
  (umask 077; openssl rand -hex 16 > "$PASSWORD_FILE")
  chmod 600 "$PASSWORD_FILE"
  echo "Created host-only $PASSWORD_FILE (mode 600)"
else
  echo "Keeping existing $PASSWORD_FILE"
fi

sudo kubectl -n "$NAMESPACE" create secret generic gitlab-initial-root \
  --from-file=password="$PASSWORD_FILE" \
  --dry-run=client -o yaml | sudo kubectl apply -f -
