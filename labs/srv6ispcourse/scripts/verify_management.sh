      #!/usr/bin/env bash
      # Verify SSH from the OSL-CORE1-PC jump host to all P/PE management IPs.
      # Mode: password (cave/Minions12345) and key (cave's SSH key, passwordless).
      # Run inside OSL-CORE1-PC (docker exec clab-srv6ispcourse-OSL-CORE1-PC ...)
      set -u
      MODE="${1:-both}"
      NODES=(
        "OSL-CORE1-P1 172.20.32.11"
"OSL-CORE1-P2 172.20.32.12"
"OSL-CORE2-P1 172.20.32.13"
"OSL-CORE2-P2 172.20.32.14"
"KRS-CORE1-P1 172.20.32.15"
"KRS-CORE1-P2 172.20.32.16"
"SVG-CORE1-P1 172.20.32.17"
"SVG-CORE1-P2 172.20.32.18"
"BGO-CORE1-P1 172.20.32.19"
"BGO-CORE1-P2 172.20.32.20"
"TRD-CORE1-P1 172.20.32.21"
"TRD-CORE1-P2 172.20.32.22"
"OSL-PE1-1 172.20.32.31"
"OSL-PE1-2 172.20.32.32"
"OSL-PE2-1 172.20.32.33"
"OSL-PE2-2 172.20.32.34"
"OSL-PE3-1 172.20.32.35"
"OSL-PE3-2 172.20.32.36"
"HAM-PE1-1 172.20.32.37"
"HAM-PE1-2 172.20.32.38"
"RJU-PE1-1 172.20.32.39"
"RJU-PE1-2 172.20.32.40"
"BGO-PE1-1 172.20.32.41"
"BGO-PE1-2 172.20.32.42"
"AES-PE1-1 172.20.32.43"
"AES-PE1-2 172.20.32.44"
"NAM-PE1-1 172.20.32.45"
"NAM-PE1-2 172.20.32.46"
"MQN-PE1-1 172.20.32.47"
"MQN-PE1-2 172.20.32.48"
"GLO-PE1-1 172.20.32.49"
"GLO-PE1-2 172.20.32.50"
"BOO-PE1-1 172.20.32.51"
"BOO-PE1-2 172.20.32.52"
"TOS-PE1-1 172.20.32.53"
"TOS-PE1-2 172.20.32.54"
      )
      pass=0; fail=0
      for entry in "${NODES[@]}"; do
        name="${entry%% *}"; ip="${entry##* }"
        if [ "$MODE" = "both" ] || [ "$MODE" = "password" ]; then
          if timeout 20 sshpass -p 'Minions12345' ssh -tt \
              -o PreferredAuthentications=password -o PubkeyAuthentication=no \
              -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
              -o ConnectTimeout=8 -o LogLevel=ERROR cave@"$ip" \
              'show version | include uptime' </dev/null >/tmp/ssh_out 2>&1 && grep -q 'uptime is' /tmp/ssh_out; then
            echo "PASS password $name ($ip)"
            pass=$((pass+1))
          else
            echo "FAIL password $name ($ip)"; head -3 /tmp/ssh_out
            fail=$((fail+1))
          fi
          sleep 2
        fi
        if [ "$MODE" = "both" ] || [ "$MODE" = "key" ]; then
          if timeout 20 ssh -tt -i ~/.ssh/id_rsa -o IdentitiesOnly=yes \
              -o PasswordAuthentication=no -o PreferredAuthentications=publickey \
              -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
              -o ConnectTimeout=8 -o LogLevel=ERROR cave@"$ip" \
              'show version | include uptime' </dev/null >/tmp/ssh_out 2>&1 && grep -q 'uptime is' /tmp/ssh_out; then
            echo "PASS key $name ($ip)"
            pass=$((pass+1))
          else
            echo "FAIL key $name ($ip)"; head -3 /tmp/ssh_out
            fail=$((fail+1))
          fi
          sleep 2
        fi
      done
      echo "RESULT pass=$pass fail=$fail"
      [ "$fail" -eq 0 ]
