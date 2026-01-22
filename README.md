# Webserver Maintenance Script

Automated health monitoring and reporting for web servers running Docker, Nginx, PostgreSQL, and related services. Generates beautiful dark-themed HTML reports with optional email delivery.

## Features

### System Monitoring
- **CPU Load** - Load averages with configurable thresholds
- **Memory Usage** - RAM and swap monitoring with percentage alerts
- **Disk Space** - All mounted filesystems with usage warnings
- **Temperature** - Hardware sensors via lm-sensors

### Web Server Checks
- **Docker Containers** - Status, health checks, resource usage (CPU, memory, network I/O)
- **Nginx** - Service status, config validation, error log analysis, connection count
- **SSL Certificates** - Expiry date monitoring with warning thresholds
- **HTTP Endpoints** - Availability and response time monitoring

### Database Monitoring
- **PostgreSQL** - Connection status, database size, active connections, long-running queries

### Security Checks
- **Fail2ban** - Jail status, ban counts
- **SSH Login Attempts** - Failed login tracking with top offenders
- **System Updates** - Available updates with security update alerts

### Services
- **Systemd Services** - Monitor critical services (docker, nginx, fail2ban, certbot, your app)
- **Network Connectivity** - External host reachability

## Requirements

- **OS**: Debian 11+, Ubuntu 20.04+, Fedora 35+, or Arch Linux
- **Python**: 3.9 or higher
- **Services**: Docker, Nginx, PostgreSQL (in Docker), fail2ban
- **Optional**: lm-sensors (for temperature monitoring)

## Quick Start

### 1. Clone the Repository

```bash
# On your server
git clone https://github.com/Tommynem/webserver-maintenance.git /opt/webserver-maintenance
cd /opt/webserver-maintenance
```

### 2. Run the Installer

```bash
sudo ./install.sh
```

This will:
- Install system dependencies
- Create Python virtual environment
- Set up directories and permissions
- Install systemd service and timer

### 3. Configure for Your Server

Edit `config.yaml` with your server's settings:

```bash
nano config.yaml
```

Key sections to customize:

```yaml
# Docker containers to monitor
docker:
  expected_containers:
    - myapp-postgres
    - myapp-backend
    - myapp-frontend

# SSL domains to check
ssl:
  domains:
    - example.com
    - www.example.com

# Database settings
database:
  container: "myapp-postgres"
  user: "myapp_user"
  name: "myapp_db"

# Endpoints to monitor
http_endpoints:
  - name: "Homepage"
    url: "https://example.com/"
    expected_status: 200
  - name: "Health Check"
    url: "https://example.com/health"
    expected_status: 200

# Systemd services to check
systemd:
  services:
    - docker
    - nginx
    - fail2ban
    - certbot.timer
    - myapp  # Your application service
```

### 4. Set Up Email Notifications (Optional)

```bash
cp .env.example .env
chmod 600 .env
nano .env
```

Configure your SMTP settings:

```bash
WEB_EMAIL_ENABLED=true
WEB_SMTP_HOST=smtp.gmail.com
WEB_SMTP_PORT=587
WEB_SMTP_USER=your-email@gmail.com
WEB_SMTP_PASSWORD=your-app-password
WEB_EMAIL_FROM=your-email@gmail.com
WEB_EMAIL_TO=admin@example.com
```

### 5. Test the Script

```bash
./venv/bin/python webserver_maintenance.py
```

Check the generated report:

```bash
ls -la reports/
# Open the latest .html file in your browser
```

### 6. Enable Automatic Runs

```bash
# Daily at 3 AM (default)
sudo systemctl enable --now webserver-maintenance.timer

# Check timer status
systemctl list-timers | grep webserver-maintenance
```

## Configuration Reference

### Thresholds

All thresholds in `config.yaml`:

| Setting | Default | Description |
|---------|---------|-------------|
| `disk_warning` | 80% | Disk usage warning threshold |
| `disk_critical` | 90% | Disk usage critical threshold |
| `memory_warning` | 80% | Memory usage warning |
| `memory_critical` | 90% | Memory usage critical |
| `cpu_load_warning` | 0.8x | CPU load multiplier (0.8 x cores) |
| `cpu_load_critical` | 1.5x | CPU load critical multiplier |
| `temp_warning` | 75C | Temperature warning |
| `temp_critical` | 90C | Temperature critical |
| `http_response_warning_ms` | 2000 | HTTP response time warning |
| `http_response_critical_ms` | 5000 | HTTP response time critical |
| `ssl.expiry_warning_days` | 30 | SSL expiry warning (days) |
| `ssl.expiry_critical_days` | 7 | SSL expiry critical (days) |

### Feature Toggles

Disable checks you don't need:

```yaml
checks:
  temperature: false      # No sensors on VPS
  database: false         # No database
  fail2ban: false         # Not using fail2ban
```

## Manual Usage

```bash
# Run with default config
./venv/bin/python webserver_maintenance.py

# Run with custom config
./venv/bin/python webserver_maintenance.py --config /path/to/config.yaml
```

### Exit Codes

| Code | Meaning |
|------|---------|
| 0 | All checks passed |
| 1 | Warnings detected |
| 2 | Critical issues found |

## Scheduling Options

Edit the timer schedule:

```bash
sudo systemctl edit webserver-maintenance.timer
```

Common schedules:

```ini
# Daily at 3 AM (default)
OnCalendar=*-*-* 03:00:00

# Every 6 hours
OnCalendar=*-*-* 00,06,12,18:00:00

# Weekly on Sunday
OnCalendar=Sun *-*-* 03:00:00

# Twice daily
OnCalendar=*-*-* 03,15:00:00
```

Then reload:

```bash
sudo systemctl daemon-reload
sudo systemctl restart webserver-maintenance.timer
```

## Troubleshooting

### View Logs

```bash
# Recent execution logs
journalctl -u webserver-maintenance -n 50

# Follow logs in real-time
journalctl -u webserver-maintenance -f

# Script-level logs
tail -f /opt/webserver-maintenance/logs/maintenance.log
```

### Manual Test

```bash
# Run service manually
sudo systemctl start webserver-maintenance

# Check status
sudo systemctl status webserver-maintenance
```

### Common Issues

**Docker permission denied:**
```bash
# Add user to docker group
sudo usermod -aG docker deploy
```

**Nginx config test fails:**
```bash
# Check nginx syntax
sudo nginx -t
```

**Email not sending:**
- Check `.env` file permissions: `chmod 600 .env`
- For Gmail: Use App Password, not account password
- Test SMTP connection manually

## File Structure

```
webserver-maintenance/
├── webserver_maintenance.py    # Main script
├── config.yaml                 # Configuration (edit this)
├── .env                        # Email credentials (create from .env.example)
├── .env.example                # Email configuration template
├── requirements.txt            # Python dependencies
├── install.sh                  # Installation script
├── uninstall.sh                # Uninstallation script
├── webserver-maintenance.service  # Systemd service template
├── webserver-maintenance.timer    # Systemd timer template
├── logs/                       # Script execution logs
├── reports/                    # Generated HTML reports
└── README.md                   # This file
```

## Uninstallation

```bash
sudo ./uninstall.sh
```

This removes systemd files and sudo permissions but preserves:
- Configuration files
- Generated reports
- Logs

To completely remove:

```bash
sudo rm -rf /opt/webserver-maintenance
```

## Related Projects

- [magical-maintenance](https://github.com/Tommynem/magical-maintenance) - NAS/storage server maintenance with SnapRAID support

## License

MIT License
