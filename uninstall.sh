#!/bin/bash
# =============================================================================
# Webserver Maintenance Script - Uninstallation
# =============================================================================
#
# This script removes the webserver maintenance script and its system components.
#
# Usage:
#   sudo ./uninstall.sh
#
# What it removes:
#   - Systemd service and timer
#   - Sudo permissions file
#   - Python virtual environment
#
# What it preserves:
#   - Configuration files (config.yaml, .env)
#   - Generated reports and logs
#   - The main script files

set -euo pipefail

# =============================================================================
# Configuration
# =============================================================================

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVICE_NAME="webserver-maintenance"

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

# =============================================================================
# Uninstallation Steps
# =============================================================================

remove_systemd_components() {
    log_info "Removing systemd components..."

    # Stop and disable timer
    if systemctl is-active --quiet "${SERVICE_NAME}.timer" 2>/dev/null; then
        systemctl stop "${SERVICE_NAME}.timer"
    fi
    if systemctl is-enabled --quiet "${SERVICE_NAME}.timer" 2>/dev/null; then
        systemctl disable "${SERVICE_NAME}.timer"
    fi

    # Stop service if running
    if systemctl is-active --quiet "${SERVICE_NAME}.service" 2>/dev/null; then
        systemctl stop "${SERVICE_NAME}.service"
    fi

    # Remove unit files
    rm -f "/etc/systemd/system/${SERVICE_NAME}.service"
    rm -f "/etc/systemd/system/${SERVICE_NAME}.timer"

    # Reload systemd
    systemctl daemon-reload

    log_success "Systemd components removed"
}

remove_sudo_permissions() {
    log_info "Removing sudo permissions..."

    local sudoers_file="/etc/sudoers.d/$SERVICE_NAME"

    if [[ -f "$sudoers_file" ]]; then
        rm -f "$sudoers_file"
        log_success "Sudo permissions removed"
    else
        log_warning "Sudoers file not found (already removed?)"
    fi
}

remove_virtual_environment() {
    log_info "Removing Python virtual environment..."

    if [[ -d "$SCRIPT_DIR/venv" ]]; then
        rm -rf "$SCRIPT_DIR/venv"
        log_success "Virtual environment removed"
    else
        log_warning "Virtual environment not found (already removed?)"
    fi
}

# =============================================================================
# Main Uninstallation
# =============================================================================

main() {
    echo ""
    echo "========================================"
    echo "  Webserver Maintenance Uninstallation"
    echo "========================================"
    echo ""

    check_root

    remove_systemd_components
    remove_sudo_permissions
    remove_virtual_environment

    echo ""
    echo "========================================"
    echo "  Uninstallation Complete!"
    echo "========================================"
    echo ""
    log_info "The following files have been preserved:"
    echo ""
    echo "  - config.yaml (your configuration)"
    echo "  - .env (your email credentials)"
    echo "  - logs/ (maintenance logs)"
    echo "  - reports/ (generated reports)"
    echo "  - Script files (webserver_maintenance.py, etc.)"
    echo ""
    log_info "To completely remove everything:"
    echo "     ${BLUE}rm -rf $SCRIPT_DIR${NC}"
    echo ""
}

main "$@"
