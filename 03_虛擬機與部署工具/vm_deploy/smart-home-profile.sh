# SmartWeatherHome Interactive Login Dashboard & Demo Shortcuts
# Strictly guarded for interactive TTY shells so scp/sftp/non-interactive ssh stay 100% clean.
case "$-" in
  *i*)
    alias status='/usr/local/bin/vm-status'
    alias demo='/usr/local/bin/vm-status'
    alias log='journalctl -q -u smart-home-web -f -n 20'
    alias api='curl -fsS http://127.0.0.1/health | python3 -m json.tool'
    alias files='ls -la /opt/smart-weather-home'
    if [ -t 1 ] && [ -x /usr/local/bin/vm-status ] && [ -z "${SMART_HOME_BANNER_SHOWN:-}" ]; then
      export SMART_HOME_BANNER_SHOWN=1
      /usr/local/bin/vm-status
    fi
    ;;
esac
