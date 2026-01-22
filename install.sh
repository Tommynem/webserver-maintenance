#!/bin/bash
# =============================================================================
# Webserver Maintenance Script - Installation
# =============================================================================
#
# This script installs the webserver maintenance script and its dependencies.
#
# Usage:
#   sudo ./install.sh
#
# What it does:
#   1. Installs system dependencies (Python, lm-sensors, etc.)
#   2. Creates Python virtual environment and installs packages
#   3. Sets up log and report directories
#   4. Configures sudo permissions for required commands
#   5. Installs systemd service and timer for scheduled runs
#
# After installation:
#   1. Edit config.yaml with your server's settings
#   2. Copy .env.example to .env and add email credentials
#   3. Test manually: ./venv/bin/python webserver_maintenance.py
#   4. Enable the timer: sudo systemctl enable --now webserver-maintenance.timer

set -euo pipefail

# =============================================================================
# Configuration
# =============================================================================

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT_NAME="webserver_maintenance.py"
SERVICE_NAME="webserver-maintenance"
INSTALL_USER="${SUDO_USER:-$(whoami)}"

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# =============================================================================
# Helper Functions
# =============================================================================

log_info() {
    echo -e "${BLUE}[INFO]${NC} $1"
}

log_success() {
    echo -e "${GREEN}[OK]${NC} $1"
}

log_warning() {
    echo -e "${YELLOW}[WARN]${NC} $1"
}

log_error() {
    echo -e "${RED}[ERROR]${NC} $1"
}

check_root() {
    if [[ $EUID -ne 0 ]]; then
        log_error "This script must be run with sudo"
        echo "Usage: sudo $0"
        exit 1
    fi
}

detect_package_manager() {
    if command -v apt &> /dev/null; then
        PKG_MANAGER="apt"
        PKG_UPDATE="apt update"
        PKG_INSTALL="apt install -y"
    elif command -v dnf &> /dev/null; then
        PKG_MANAGER="dnf"
        PKG_UPDATE="dnf check-update || true"
        PKG_INSTALL="dnf install -y"
    elif command -v pacman &> /dev/null; then
        PKG_MANAGER="pacman"
        PKG_UPDATE="pacman -Sy"
        PKG_INSTALL="pacman -S --noconfirm"
    else
        log_error "Unsupported package manager. Please install dependencies manually."
        exit 1
    fi
    log_info "Detected package manager: $PKG_MANAGER"
}

# =============================================================================
# Installation Steps
# =============================================================================

install_system_dependencies() {
    log_info "Installing system dependencies..."

    $PKG_UPDATE

    # Common packages
    local packages="python3 python3-pip python3-venv lm-sensors curl"

    case $PKG_MANAGER in
        apt)
            $PKG_INSTALL $packages
            ;;
        dnf)
            $PKG_INSTALL $packages
            ;;
        pacman)
            $PKG_INSTALL python python-pip lm_sensors curl
            ;;
    esac

    log_success "System dependencies installed"
}

setup_python_environment() {
    log_info "Setting up Python virtual environment..."

    cd "$SCRIPT_DIR"

    # Create virtual environment
    python3 -m venv venv

    # Install dependencies
    ./venv/bin/pip install --upgrade pip
    ./venv/bin/pip install -r requirements.txt

    # Fix ownership
    chown -R "$INSTALL_USER:$INSTALL_USER" venv

    log_success "Python environment configured"
}

create_directories() {
    log_info "Creating directories..."

    mkdir -p "$SCRIPT_DIR/logs"
    mkdir -p "$SCRIPT_DIR/reports"

    chown -R "$INSTALL_USER:$INSTALL_USER" "$SCRIPT_DIR/logs"
    chown -R "$INSTALL_USER:$INSTALL_USER" "$SCRIPT_DIR/reports"

    log_success "Directories created"
}

configure_sensors() {
    log_info "Configuring system sensors..."

    if command -v sensors-detect &> /dev/null; then
        log_warning "Running sensors-detect (press Enter to accept defaults)..."
        # Run sensors-detect with automatic yes to all
        yes "" | sensors-detect --auto &> /dev/null || true
        log_success "Sensors configured"
    else
        log_warning "sensors-detect not available, skipping sensor configuration"
    fi
}

setup_sudo_permissions() {
    log_info "Configuring sudo permissions..."

    # Create sudoers file for maintenance script
    local sudoers_file="/etc/sudoers.d/$SERVICE_NAME"

    cat > "$sudoers_file" << EOF
# Webserver Maintenance Script sudo permissions
# Allows running specific commands without password for maintenance checks

# Nginx configuration test
$INSTALL_USER ALL=(ALL) NOPASSWD: /usr/sbin/nginx -t

# Read nginx error logs
$INSTALL_USER ALL=(ALL) NOPASSWD: /usr/bin/tail -n * /var/log/nginx/*

# Fail2ban status
$INSTALL_USER ALL=(ALL) NOPASSWD: /usr/bin/fail2ban-client status
$INSTALL_USER ALL=(ALL) NOPASSWD: /usr/bin/fail2ban-client status *

# Certbot (for certificate checks if needed)
$INSTALL_USER ALL=(ALL) NOPASSWD: /usr/bin/certbot certificates
EOF

    # Validate sudoers file
    if visudo -cf "$sudoers_file"; then
        chmod 440 "$sudoers_file"
        log_success "Sudo permissions configured"
    else
        log_error "Invalid sudoers file - removing"
        rm -f "$sudoers_file"
        exit 1
    fi
}

install_systemd_service() {
    log_info "Installing systemd service and timer..."

    # Install service file
    cat > "/etc/systemd/system/${SERVICE_NAME}.service" << EOF
[Unit]
Description=Webserver Maintenance Script
After=network-online.target docker.service
Wants=network-online.target
Requires=docker.service

[Service]
Type=oneshot
User=$INSTALL_USER
Group=$INSTALL_USER
WorkingDirectory=$SCRIPT_DIR
ExecStart=$SCRIPT_DIR/venv/bin/python $SCRIPT_DIR/$SCRIPT_NAME --config $SCRIPT_DIR/config.yaml
StandardOutput=journal
StandardError=journal
SyslogIdentifier=$SERVICE_NAME

# Generous timeout for all checks to complete
TimeoutStartSec=600

# Run at lower priority to minimize impact
Nice=10
IOSchedulingClass=idle

[Install]
WantedBy=multi-user.target
EOF

    # Install timer file
    cat > "/etc/systemd/system/${SERVICE_NAME}.timer" << EOF
[Unit]
Description=Webserver Maintenance Script Timer
Documentation=https://github.com/Tommynem/webserver-maintenance

[Timer]
# Run daily at 3 AM
OnCalendar=*-*-* 03:00:00

# Add random delay up to 30 minutes to avoid thundering herd
RandomizedDelaySec=1800

# Run missed executions on startup
Persistent=true

# Allow 15 minute accuracy window
AccuracySec=15min

[Install]
WantedBy=timers.target
EOF

    # Reload systemd
    systemctl daemon-reload

    log_success "Systemd service and timer installed"
}

# =============================================================================
# Main Installation
# =============================================================================

main() {
    echo ""
    echo "========================================"
    echo "  Webserver Maintenance Installation"
    echo "========================================"
    echo ""

    check_root
    detect_package_manager

    install_system_dependencies
    setup_python_environment
    create_directories
    configure_sensors
    setup_sudo_permissions
    install_systemd_service

    echo ""
    echo "========================================"
    echo "  Installation Complete!"
    echo "========================================"
    echo ""
    log_info "Next steps:"
    echo ""
    echo "  1. Edit configuration:"
    echo "     ${BLUE}nano $SCRIPT_DIR/config.yaml${NC}"
    echo ""
    echo "     Update the following sections for your server:"
    echo "     - docker.expected_containers (your container names)"
    echo "     - ssl.domains (your domain names)"
    echo "     - database settings"
    echo "     - http_endpoints (your health check URLs)"
    echo "     - systemd.services (your service names)"
    echo ""
    echo "  2. Set up email notifications (optional):"
    echo "     ${BLUE}cp $SCRIPT_DIR/.env.example $SCRIPT_DIR/.env${NC}"
    echo "     ${BLUE}chmod 600 $SCRIPT_DIR/.env${NC}"
    echo "     ${BLUE}nano $SCRIPT_DIR/.env${NC}"
    echo ""
    echo "  3. Test the script manually:"
    echo "     ${BLUE}$SCRIPT_DIR/venv/bin/python $SCRIPT_DIR/$SCRIPT_NAME${NC}"
    echo ""
    echo "  4. Check generated report:"
    echo "     ${BLUE}ls -la $SCRIPT_DIR/reports/${NC}"
    echo ""
    echo "  5. Enable automatic daily runs:"
    echo "     ${BLUE}sudo systemctl enable --now ${SERVICE_NAME}.timer${NC}"
    echo ""
    echo "  6. Check timer status:"
    echo "     ${BLUE}systemctl list-timers | grep $SERVICE_NAME${NC}"
    echo ""
    echo "  7. View logs:"
    echo "     ${BLUE}journalctl -u $SERVICE_NAME -f${NC}"
    echo ""
}

main "$@"
