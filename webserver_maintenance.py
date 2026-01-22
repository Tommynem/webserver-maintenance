#!/usr/bin/env python3
"""
Webserver Maintenance Script

A comprehensive maintenance and monitoring script for web servers running:
- Docker containers (backend, frontend, database)
- Nginx reverse proxy with SSL
- PostgreSQL database
- Systemd services

Generates HTML reports with dark theme styling and optional email delivery.

Usage:
    python webserver_maintenance.py [--config CONFIG_FILE]

Exit Codes:
    0 - All checks passed
    1 - Warnings detected
    2 - Critical issues found
"""

import argparse
import datetime
from html import escape as html_escape
import logging
import os
import re
import shutil
import smtplib
import socket
import subprocess
import sys
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from typing import Any, Optional

import yaml

# Try to import optional dependencies
try:
    import psutil
    HAS_PSUTIL = True
except ImportError:
    HAS_PSUTIL = False

# Constants
SCRIPT_DIR = Path(__file__).parent.resolve()
DEFAULT_CONFIG = SCRIPT_DIR / "config.yaml"
LOG_DIR = SCRIPT_DIR / "logs"
REPORT_DIR = SCRIPT_DIR / "reports"

# Status levels
STATUS_OK = "ok"
STATUS_WARNING = "warning"
STATUS_CRITICAL = "critical"
STATUS_UNKNOWN = "unknown"

# Exit codes
EXIT_OK = 0
EXIT_WARNING = 1
EXIT_CRITICAL = 2


class WebserverMaintenance:
    """Main maintenance class for webserver monitoring."""

    def __init__(self, config_path: Path):
        self.config_path = config_path
        self.config = self._load_config()
        self.results: dict[str, Any] = {}
        self.overall_status = STATUS_OK
        self._setup_logging()

    def _load_config(self) -> dict:
        """Load configuration from YAML file."""
        if not self.config_path.exists():
            print(f"Config file not found: {self.config_path}")
            sys.exit(EXIT_CRITICAL)

        with open(self.config_path) as f:
            config = yaml.safe_load(f)

        # Load environment variables for sensitive data
        self._load_env_file()

        return config

    def _load_env_file(self) -> None:
        """Load environment variables from .env file."""
        env_file = SCRIPT_DIR / ".env"
        if env_file.exists():
            with open(env_file) as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#") and "=" in line:
                        key, value = line.split("=", 1)
                        os.environ.setdefault(key.strip(), value.strip().strip('"\''))

    def _setup_logging(self) -> None:
        """Configure logging."""
        LOG_DIR.mkdir(parents=True, exist_ok=True)

        log_level = getattr(
            logging, self.config.get("general", {}).get("log_level", "INFO").upper()
        )

        logging.basicConfig(
            level=log_level,
            format="%(asctime)s - %(levelname)s - %(message)s",
            handlers=[
                logging.FileHandler(LOG_DIR / "maintenance.log"),
                logging.StreamHandler(),
            ],
        )
        self.logger = logging.getLogger(__name__)

    def _run_command(
        self, cmd: list[str], timeout: int = 60, check: bool = False
    ) -> tuple[int, str, str]:
        """Run a shell command and return (returncode, stdout, stderr)."""
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=check,
            )
            return result.returncode, result.stdout, result.stderr
        except subprocess.TimeoutExpired:
            return -1, "", f"Command timed out after {timeout}s"
        except subprocess.CalledProcessError as e:
            return e.returncode, e.stdout or "", e.stderr or ""
        except Exception as e:
            return -1, "", str(e)

    def _update_overall_status(self, status: str) -> None:
        """Update overall status based on check result."""
        if status == STATUS_CRITICAL:
            self.overall_status = STATUS_CRITICAL
        elif status == STATUS_WARNING and self.overall_status != STATUS_CRITICAL:
            self.overall_status = STATUS_WARNING

    # =========================================================================
    # System Information Checks
    # =========================================================================

    def check_system_info(self) -> dict:
        """Gather basic system information."""
        self.logger.info("Checking system information...")

        info = {
            "hostname": socket.gethostname(),
            "timestamp": datetime.datetime.now().isoformat(),
            "kernel": "",
            "uptime": "",
            "os_release": "",
        }

        # Kernel version
        rc, stdout, _ = self._run_command(["uname", "-r"])
        if rc == 0:
            info["kernel"] = stdout.strip()

        # Uptime
        rc, stdout, _ = self._run_command(["uptime", "-p"])
        if rc == 0:
            info["uptime"] = stdout.strip()

        # OS release
        if Path("/etc/os-release").exists():
            with open("/etc/os-release") as f:
                for line in f:
                    if line.startswith("PRETTY_NAME="):
                        info["os_release"] = line.split("=", 1)[1].strip().strip('"')
                        break

        self.results["system_info"] = info
        return info

    def check_cpu_load(self) -> dict:
        """Check CPU load averages."""
        self.logger.info("Checking CPU load...")

        thresholds = self.config.get("thresholds", {})
        warn_multiplier = thresholds.get("cpu_load_warning", 0.8)
        crit_multiplier = thresholds.get("cpu_load_critical", 1.5)

        result = {"status": STATUS_OK, "load_1": 0, "load_5": 0, "load_15": 0, "cpu_count": 1}

        try:
            load_1, load_5, load_15 = os.getloadavg()
            cpu_count = os.cpu_count() or 1

            result["load_1"] = round(load_1, 2)
            result["load_5"] = round(load_5, 2)
            result["load_15"] = round(load_15, 2)
            result["cpu_count"] = cpu_count

            warn_threshold = cpu_count * warn_multiplier
            crit_threshold = cpu_count * crit_multiplier

            if load_5 >= crit_threshold:
                result["status"] = STATUS_CRITICAL
                result["message"] = f"CPU load critical: {load_5:.2f} (threshold: {crit_threshold:.2f})"
            elif load_5 >= warn_threshold:
                result["status"] = STATUS_WARNING
                result["message"] = f"CPU load elevated: {load_5:.2f} (threshold: {warn_threshold:.2f})"
            else:
                result["message"] = f"CPU load normal: {load_5:.2f}"

        except Exception as e:
            result["status"] = STATUS_UNKNOWN
            result["message"] = f"Failed to get CPU load: {e}"

        self._update_overall_status(result["status"])
        self.results["cpu_load"] = result
        return result

    def check_memory(self) -> dict:
        """Check memory usage."""
        self.logger.info("Checking memory usage...")

        thresholds = self.config.get("thresholds", {})
        warn_pct = thresholds.get("memory_warning", 80)
        crit_pct = thresholds.get("memory_critical", 90)

        result = {"status": STATUS_OK, "ram": {}, "swap": {}}

        if HAS_PSUTIL:
            # Use psutil for accurate memory info
            mem = psutil.virtual_memory()
            swap = psutil.swap_memory()

            result["ram"] = {
                "total_gb": round(mem.total / (1024**3), 2),
                "used_gb": round(mem.used / (1024**3), 2),
                "available_gb": round(mem.available / (1024**3), 2),
                "percent": mem.percent,
            }

            result["swap"] = {
                "total_gb": round(swap.total / (1024**3), 2),
                "used_gb": round(swap.used / (1024**3), 2),
                "percent": swap.percent if swap.total > 0 else 0,
            }

            if mem.percent >= crit_pct:
                result["status"] = STATUS_CRITICAL
                result["message"] = f"Memory critical: {mem.percent:.1f}% used"
            elif mem.percent >= warn_pct:
                result["status"] = STATUS_WARNING
                result["message"] = f"Memory elevated: {mem.percent:.1f}% used"
            else:
                result["message"] = f"Memory usage: {mem.percent:.1f}%"
        else:
            # Fallback to /proc/meminfo
            try:
                with open("/proc/meminfo") as f:
                    meminfo = {}
                    for line in f:
                        parts = line.split()
                        if len(parts) >= 2:
                            key = parts[0].rstrip(":")
                            value = int(parts[1])
                            meminfo[key] = value

                total = meminfo.get("MemTotal", 0)
                available = meminfo.get("MemAvailable", 0)
                used = total - available
                percent = (used / total * 100) if total > 0 else 0

                result["ram"] = {
                    "total_gb": round(total / (1024**2), 2),
                    "used_gb": round(used / (1024**2), 2),
                    "available_gb": round(available / (1024**2), 2),
                    "percent": round(percent, 1),
                }

                swap_total = meminfo.get("SwapTotal", 0)
                swap_free = meminfo.get("SwapFree", 0)
                swap_used = swap_total - swap_free
                swap_percent = (swap_used / swap_total * 100) if swap_total > 0 else 0

                result["swap"] = {
                    "total_gb": round(swap_total / (1024**2), 2),
                    "used_gb": round(swap_used / (1024**2), 2),
                    "percent": round(swap_percent, 1),
                }

                if percent >= crit_pct:
                    result["status"] = STATUS_CRITICAL
                    result["message"] = f"Memory critical: {percent:.1f}% used"
                elif percent >= warn_pct:
                    result["status"] = STATUS_WARNING
                    result["message"] = f"Memory elevated: {percent:.1f}% used"
                else:
                    result["message"] = f"Memory usage: {percent:.1f}%"

            except Exception as e:
                result["status"] = STATUS_UNKNOWN
                result["message"] = f"Failed to read memory info: {e}"

        self._update_overall_status(result["status"])
        self.results["memory"] = result
        return result

    def check_disk_space(self) -> dict:
        """Check disk space on all mounted filesystems."""
        self.logger.info("Checking disk space...")

        thresholds = self.config.get("thresholds", {})
        warn_pct = thresholds.get("disk_warning", 80)
        crit_pct = thresholds.get("disk_critical", 90)

        result = {"status": STATUS_OK, "filesystems": [], "message": ""}

        # Filesystems to skip
        skip_fs = {"tmpfs", "devtmpfs", "squashfs", "overlay", "none"}
        skip_mounts = {"/boot/efi", "/snap"}

        rc, stdout, _ = self._run_command(["df", "-h", "--output=source,fstype,size,used,avail,pcent,target"])
        if rc == 0:
            lines = stdout.strip().split("\n")[1:]  # Skip header
            critical_mounts = []
            warning_mounts = []

            for line in lines:
                parts = line.split()
                if len(parts) >= 7:
                    source = parts[0]
                    fstype = parts[1]
                    size = parts[2]
                    used = parts[3]
                    avail = parts[4]
                    pcent_str = parts[5].rstrip("%")
                    mount = " ".join(parts[6:])

                    # Skip special filesystems
                    if fstype in skip_fs or any(mount.startswith(s) for s in skip_mounts):
                        continue

                    try:
                        pcent = int(pcent_str)
                    except ValueError:
                        pcent = 0

                    fs_info = {
                        "mount": mount,
                        "source": source,
                        "fstype": fstype,
                        "size": size,
                        "used": used,
                        "available": avail,
                        "percent": pcent,
                        "status": STATUS_OK,
                    }

                    if pcent >= crit_pct:
                        fs_info["status"] = STATUS_CRITICAL
                        critical_mounts.append(f"{mount} ({pcent}%)")
                    elif pcent >= warn_pct:
                        fs_info["status"] = STATUS_WARNING
                        warning_mounts.append(f"{mount} ({pcent}%)")

                    result["filesystems"].append(fs_info)

            if critical_mounts:
                result["status"] = STATUS_CRITICAL
                result["message"] = f"Critical disk usage: {', '.join(critical_mounts)}"
            elif warning_mounts:
                result["status"] = STATUS_WARNING
                result["message"] = f"Elevated disk usage: {', '.join(warning_mounts)}"
            else:
                result["message"] = "All filesystems within thresholds"
        else:
            result["status"] = STATUS_UNKNOWN
            result["message"] = "Failed to check disk space"

        self._update_overall_status(result["status"])
        self.results["disk_space"] = result
        return result

    def check_temperatures(self) -> dict:
        """Check system temperatures using sensors."""
        self.logger.info("Checking temperatures...")

        if not self.config.get("checks", {}).get("temperature", True):
            self.results["temperatures"] = {"status": STATUS_OK, "skipped": True}
            return self.results["temperatures"]

        thresholds = self.config.get("thresholds", {})
        warn_temp = thresholds.get("temp_warning", 75)
        crit_temp = thresholds.get("temp_critical", 90)

        result = {"status": STATUS_OK, "sensors": [], "message": ""}

        # Check if sensors command is available
        if not shutil.which("sensors"):
            result["status"] = STATUS_UNKNOWN
            result["message"] = "sensors command not available (install lm-sensors)"
            self.results["temperatures"] = result
            return result

        rc, stdout, _ = self._run_command(["sensors", "-j"])
        if rc == 0:
            try:
                import json
                sensors_data = json.loads(stdout)
                max_temp = 0
                critical_sensors = []
                warning_sensors = []

                for chip, chip_data in sensors_data.items():
                    if not isinstance(chip_data, dict):
                        continue

                    for sensor_name, sensor_data in chip_data.items():
                        if not isinstance(sensor_data, dict):
                            continue

                        for key, value in sensor_data.items():
                            if key.endswith("_input") and isinstance(value, (int, float)):
                                temp = float(value)
                                if temp > max_temp:
                                    max_temp = temp

                                sensor_info = {
                                    "chip": chip,
                                    "sensor": sensor_name,
                                    "temp": temp,
                                    "status": STATUS_OK,
                                }

                                if temp >= crit_temp:
                                    sensor_info["status"] = STATUS_CRITICAL
                                    critical_sensors.append(f"{sensor_name}: {temp}C")
                                elif temp >= warn_temp:
                                    sensor_info["status"] = STATUS_WARNING
                                    warning_sensors.append(f"{sensor_name}: {temp}C")

                                result["sensors"].append(sensor_info)

                result["max_temp"] = max_temp

                if critical_sensors:
                    result["status"] = STATUS_CRITICAL
                    result["message"] = f"Critical temps: {', '.join(critical_sensors)}"
                elif warning_sensors:
                    result["status"] = STATUS_WARNING
                    result["message"] = f"Elevated temps: {', '.join(warning_sensors)}"
                else:
                    result["message"] = f"Max temperature: {max_temp:.1f}C"

            except (json.JSONDecodeError, Exception) as e:
                result["status"] = STATUS_UNKNOWN
                result["message"] = f"Failed to parse sensors output: {e}"
        else:
            result["status"] = STATUS_UNKNOWN
            result["message"] = "Failed to run sensors command"

        self._update_overall_status(result["status"])
        self.results["temperatures"] = result
        return result

    # =========================================================================
    # Docker Container Checks
    # =========================================================================

    def check_docker_containers(self) -> dict:
        """Check Docker container status and health."""
        self.logger.info("Checking Docker containers...")

        if not self.config.get("checks", {}).get("docker", True):
            self.results["docker"] = {"status": STATUS_OK, "skipped": True}
            return self.results["docker"]

        result = {"status": STATUS_OK, "containers": [], "message": ""}

        # Check if docker is available
        if not shutil.which("docker"):
            result["status"] = STATUS_UNKNOWN
            result["message"] = "Docker not installed"
            self.results["docker"] = result
            return result

        # Get container list with status
        rc, stdout, stderr = self._run_command([
            "docker", "ps", "-a",
            "--format", "{{.Names}}\t{{.Status}}\t{{.Image}}\t{{.Ports}}"
        ])

        if rc != 0:
            result["status"] = STATUS_UNKNOWN
            result["message"] = f"Failed to list containers: {stderr}"
            self.results["docker"] = result
            return result

        expected_containers = self.config.get("docker", {}).get("expected_containers", [])
        found_containers = set()
        unhealthy = []
        stopped = []

        for line in stdout.strip().split("\n"):
            if not line:
                continue

            parts = line.split("\t")
            if len(parts) >= 3:
                name = parts[0]
                status = parts[1]
                image = parts[2]
                ports = parts[3] if len(parts) > 3 else ""

                found_containers.add(name)

                container_info = {
                    "name": name,
                    "status": status,
                    "image": image,
                    "ports": ports,
                    "health": STATUS_OK,
                }

                # Check container status
                status_lower = status.lower()
                if "up" in status_lower:
                    if "(unhealthy)" in status_lower:
                        container_info["health"] = STATUS_CRITICAL
                        unhealthy.append(name)
                    elif "(healthy)" in status_lower:
                        container_info["health"] = STATUS_OK
                    else:
                        # No health check or starting
                        container_info["health"] = STATUS_OK
                else:
                    # Container not running
                    container_info["health"] = STATUS_WARNING
                    if name in expected_containers:
                        stopped.append(name)

                result["containers"].append(container_info)

        # Check for missing expected containers
        missing = set(expected_containers) - found_containers
        if missing:
            stopped.extend(list(missing))

        if unhealthy:
            result["status"] = STATUS_CRITICAL
            result["message"] = f"Unhealthy containers: {', '.join(unhealthy)}"
        elif stopped:
            result["status"] = STATUS_WARNING
            result["message"] = f"Stopped/missing containers: {', '.join(stopped)}"
        else:
            result["message"] = f"{len(result['containers'])} containers running"

        # Get container resource usage
        rc, stdout, _ = self._run_command([
            "docker", "stats", "--no-stream",
            "--format", "{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}\t{{.NetIO}}\t{{.BlockIO}}"
        ])

        if rc == 0:
            stats = {}
            for line in stdout.strip().split("\n"):
                if not line:
                    continue
                parts = line.split("\t")
                if len(parts) >= 5:
                    stats[parts[0]] = {
                        "cpu": parts[1],
                        "memory": parts[2],
                        "net_io": parts[3],
                        "block_io": parts[4],
                    }

            for container in result["containers"]:
                if container["name"] in stats:
                    container["stats"] = stats[container["name"]]

        self._update_overall_status(result["status"])
        self.results["docker"] = result
        return result

    # =========================================================================
    # Nginx Checks
    # =========================================================================

    def check_nginx(self) -> dict:
        """Check Nginx status and configuration."""
        self.logger.info("Checking Nginx...")

        if not self.config.get("checks", {}).get("nginx", True):
            self.results["nginx"] = {"status": STATUS_OK, "skipped": True}
            return self.results["nginx"]

        result = {"status": STATUS_OK, "message": "", "details": {}}

        # Check if nginx is running
        rc, stdout, _ = self._run_command(["systemctl", "is-active", "nginx"])
        nginx_active = rc == 0 and stdout.strip() == "active"

        result["details"]["service_active"] = nginx_active

        if not nginx_active:
            result["status"] = STATUS_CRITICAL
            result["message"] = "Nginx service not running"
            self._update_overall_status(result["status"])
            self.results["nginx"] = result
            return result

        # Check nginx config syntax
        rc, stdout, stderr = self._run_command(["sudo", "nginx", "-t"])
        config_ok = rc == 0
        result["details"]["config_valid"] = config_ok

        if not config_ok:
            result["status"] = STATUS_WARNING
            result["details"]["config_error"] = stderr.strip()

        # Get nginx version
        rc, stdout, _ = self._run_command(["nginx", "-v"])
        if rc == 0:
            result["details"]["version"] = stderr.strip() if stderr else stdout.strip()

        # Check active connections (if stub_status is enabled)
        nginx_status_url = self.config.get("nginx", {}).get("status_url", "")
        if nginx_status_url:
            rc, stdout, _ = self._run_command(["curl", "-s", nginx_status_url])
            if rc == 0:
                # Parse nginx stub_status output
                lines = stdout.strip().split("\n")
                for line in lines:
                    if line.startswith("Active connections:"):
                        result["details"]["active_connections"] = int(line.split(":")[1].strip())

        # Check recent error logs
        error_log = self.config.get("nginx", {}).get("error_log", "/var/log/nginx/error.log")
        if Path(error_log).exists():
            rc, stdout, _ = self._run_command(["sudo", "tail", "-n", "50", error_log])
            if rc == 0:
                recent_errors = []
                for line in stdout.strip().split("\n"):
                    if "[error]" in line or "[crit]" in line or "[alert]" in line:
                        recent_errors.append(line)

                result["details"]["recent_errors"] = len(recent_errors)
                if recent_errors:
                    result["details"]["last_errors"] = recent_errors[-5:]  # Last 5 errors

                    thresholds = self.config.get("nginx", {})
                    max_errors = thresholds.get("max_recent_errors", 10)

                    if len(recent_errors) >= max_errors:
                        if result["status"] != STATUS_CRITICAL:
                            result["status"] = STATUS_WARNING
                            result["message"] = f"High error rate: {len(recent_errors)} errors in last 50 lines"

        if result["status"] == STATUS_OK:
            result["message"] = "Nginx running and healthy"

        self._update_overall_status(result["status"])
        self.results["nginx"] = result
        return result

    # =========================================================================
    # SSL Certificate Checks
    # =========================================================================

    def check_ssl_certificates(self) -> dict:
        """Check SSL certificate expiry dates."""
        self.logger.info("Checking SSL certificates...")

        if not self.config.get("checks", {}).get("ssl", True):
            self.results["ssl"] = {"status": STATUS_OK, "skipped": True}
            return self.results["ssl"]

        result = {"status": STATUS_OK, "certificates": [], "message": ""}

        domains = self.config.get("ssl", {}).get("domains", [])
        warn_days = self.config.get("ssl", {}).get("expiry_warning_days", 30)
        crit_days = self.config.get("ssl", {}).get("expiry_critical_days", 7)

        expiring_soon = []
        expired = []

        for domain in domains:
            cert_info = {"domain": domain, "status": STATUS_OK}

            # Use openssl to check certificate
            rc, stdout, stderr = self._run_command([
                "openssl", "s_client",
                "-servername", domain,
                "-connect", f"{domain}:443",
            ], timeout=10)

            if rc != 0 and "CONNECTED" not in stdout:
                cert_info["status"] = STATUS_CRITICAL
                cert_info["error"] = "Failed to connect"
                expired.append(domain)
                result["certificates"].append(cert_info)
                continue

            # Get certificate info
            process = subprocess.Popen(
                ["openssl", "x509", "-noout", "-dates"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            dates_out, _ = process.communicate(input=stdout, timeout=10)

            for line in dates_out.strip().split("\n"):
                if line.startswith("notAfter="):
                    expiry_str = line.split("=", 1)[1]
                    # Parse date: "Dec 31 23:59:59 2024 GMT"
                    try:
                        expiry_date = datetime.datetime.strptime(
                            expiry_str, "%b %d %H:%M:%S %Y %Z"
                        )
                        days_until_expiry = (expiry_date - datetime.datetime.now()).days
                        cert_info["expiry_date"] = expiry_date.isoformat()
                        cert_info["days_until_expiry"] = days_until_expiry

                        if days_until_expiry <= 0:
                            cert_info["status"] = STATUS_CRITICAL
                            expired.append(f"{domain} (expired)")
                        elif days_until_expiry <= crit_days:
                            cert_info["status"] = STATUS_CRITICAL
                            expired.append(f"{domain} ({days_until_expiry}d)")
                        elif days_until_expiry <= warn_days:
                            cert_info["status"] = STATUS_WARNING
                            expiring_soon.append(f"{domain} ({days_until_expiry}d)")

                    except ValueError as e:
                        cert_info["status"] = STATUS_UNKNOWN
                        cert_info["error"] = f"Failed to parse date: {e}"

            result["certificates"].append(cert_info)

        if expired:
            result["status"] = STATUS_CRITICAL
            result["message"] = f"Expired/critical: {', '.join(expired)}"
        elif expiring_soon:
            result["status"] = STATUS_WARNING
            result["message"] = f"Expiring soon: {', '.join(expiring_soon)}"
        else:
            result["message"] = f"All {len(domains)} certificates valid"

        self._update_overall_status(result["status"])
        self.results["ssl"] = result
        return result

    # =========================================================================
    # Database Checks
    # =========================================================================

    def check_database(self) -> dict:
        """Check PostgreSQL database health."""
        self.logger.info("Checking database...")

        if not self.config.get("checks", {}).get("database", True):
            self.results["database"] = {"status": STATUS_OK, "skipped": True}
            return self.results["database"]

        result = {"status": STATUS_OK, "message": "", "details": {}}

        db_config = self.config.get("database", {})
        container_name = db_config.get("container", "vuw-postgres")
        db_user = db_config.get("user", "postgres")
        db_name = db_config.get("name", "postgres")

        # Check if we can connect to the database
        rc, stdout, stderr = self._run_command([
            "docker", "exec", container_name,
            "pg_isready", "-U", db_user, "-d", db_name
        ])

        if rc != 0:
            result["status"] = STATUS_CRITICAL
            result["message"] = "Database not ready"
            result["details"]["error"] = stderr.strip()
            self._update_overall_status(result["status"])
            self.results["database"] = result
            return result

        result["details"]["connection"] = "ready"

        # Get database size
        rc, stdout, _ = self._run_command([
            "docker", "exec", container_name,
            "psql", "-U", db_user, "-d", db_name, "-t", "-c",
            f"SELECT pg_size_pretty(pg_database_size('{db_name}'));"
        ])
        if rc == 0:
            result["details"]["size"] = stdout.strip()

        # Get active connections
        rc, stdout, _ = self._run_command([
            "docker", "exec", container_name,
            "psql", "-U", db_user, "-d", db_name, "-t", "-c",
            "SELECT count(*) FROM pg_stat_activity WHERE state = 'active';"
        ])
        if rc == 0:
            result["details"]["active_connections"] = int(stdout.strip())

        # Get database uptime
        rc, stdout, _ = self._run_command([
            "docker", "exec", container_name,
            "psql", "-U", db_user, "-d", db_name, "-t", "-c",
            "SELECT now() - pg_postmaster_start_time();"
        ])
        if rc == 0:
            result["details"]["uptime"] = stdout.strip()

        # Check for long-running queries
        rc, stdout, _ = self._run_command([
            "docker", "exec", container_name,
            "psql", "-U", db_user, "-d", db_name, "-t", "-c",
            """SELECT count(*) FROM pg_stat_activity
               WHERE state = 'active'
               AND now() - query_start > interval '5 minutes';"""
        ])
        if rc == 0:
            long_queries = int(stdout.strip())
            result["details"]["long_running_queries"] = long_queries
            if long_queries > 0:
                result["status"] = STATUS_WARNING
                result["message"] = f"{long_queries} long-running queries detected"

        if result["status"] == STATUS_OK:
            result["message"] = "Database healthy"

        self._update_overall_status(result["status"])
        self.results["database"] = result
        return result

    # =========================================================================
    # HTTP Endpoint Checks
    # =========================================================================

    def check_http_endpoints(self) -> dict:
        """Check HTTP endpoint availability and response times."""
        self.logger.info("Checking HTTP endpoints...")

        if not self.config.get("checks", {}).get("http_endpoints", True):
            self.results["http_endpoints"] = {"status": STATUS_OK, "skipped": True}
            return self.results["http_endpoints"]

        result = {"status": STATUS_OK, "endpoints": [], "message": ""}

        endpoints = self.config.get("http_endpoints", [])
        warn_ms = self.config.get("thresholds", {}).get("http_response_warning_ms", 2000)
        crit_ms = self.config.get("thresholds", {}).get("http_response_critical_ms", 5000)

        failed = []
        slow = []

        for endpoint in endpoints:
            url = endpoint.get("url", "")
            name = endpoint.get("name", url)
            expected_status = endpoint.get("expected_status", 200)

            ep_result = {"name": name, "url": url, "status": STATUS_OK}

            # Use curl to check endpoint
            rc, stdout, stderr = self._run_command([
                "curl", "-s", "-o", "/dev/null",
                "-w", "%{http_code},%{time_total}",
                "-m", "10",  # 10 second timeout
                url
            ])

            if rc != 0:
                ep_result["status"] = STATUS_CRITICAL
                ep_result["error"] = "Connection failed"
                failed.append(name)
            else:
                parts = stdout.strip().split(",")
                if len(parts) >= 2:
                    http_code = int(parts[0])
                    response_time_ms = float(parts[1]) * 1000

                    ep_result["http_code"] = http_code
                    ep_result["response_time_ms"] = round(response_time_ms, 2)

                    if http_code != expected_status:
                        ep_result["status"] = STATUS_CRITICAL
                        failed.append(f"{name} (HTTP {http_code})")
                    elif response_time_ms >= crit_ms:
                        ep_result["status"] = STATUS_CRITICAL
                        slow.append(f"{name} ({response_time_ms:.0f}ms)")
                    elif response_time_ms >= warn_ms:
                        ep_result["status"] = STATUS_WARNING
                        slow.append(f"{name} ({response_time_ms:.0f}ms)")

            result["endpoints"].append(ep_result)

        if failed:
            result["status"] = STATUS_CRITICAL
            result["message"] = f"Failed endpoints: {', '.join(failed)}"
        elif slow:
            result["status"] = STATUS_WARNING
            result["message"] = f"Slow endpoints: {', '.join(slow)}"
        else:
            result["message"] = f"All {len(endpoints)} endpoints healthy"

        self._update_overall_status(result["status"])
        self.results["http_endpoints"] = result
        return result

    # =========================================================================
    # Systemd Services Check
    # =========================================================================

    def check_systemd_services(self) -> dict:
        """Check status of important systemd services."""
        self.logger.info("Checking systemd services...")

        if not self.config.get("checks", {}).get("systemd", True):
            self.results["systemd"] = {"status": STATUS_OK, "skipped": True}
            return self.results["systemd"]

        result = {"status": STATUS_OK, "services": [], "failed_services": [], "message": ""}

        # Check specific services from config
        services = self.config.get("systemd", {}).get("services", [
            "docker", "nginx", "fail2ban", "certbot.timer"
        ])

        for service in services:
            svc_result = {"name": service, "status": STATUS_OK, "active": False, "enabled": False}

            # Check if active
            rc, stdout, _ = self._run_command(["systemctl", "is-active", service])
            svc_result["active"] = rc == 0 and stdout.strip() == "active"

            # Check if enabled
            rc, stdout, _ = self._run_command(["systemctl", "is-enabled", service])
            svc_result["enabled"] = rc == 0 and stdout.strip() == "enabled"

            if not svc_result["active"]:
                svc_result["status"] = STATUS_CRITICAL
                result["failed_services"].append(service)

            result["services"].append(svc_result)

        # Also check for any failed units system-wide
        rc, stdout, _ = self._run_command(["systemctl", "--failed", "--no-legend"])
        if rc == 0 and stdout.strip():
            for line in stdout.strip().split("\n"):
                parts = line.split()
                if parts:
                    unit_name = parts[0]
                    if unit_name not in result["failed_services"]:
                        result["failed_services"].append(unit_name)
                        result["services"].append({
                            "name": unit_name,
                            "status": STATUS_CRITICAL,
                            "active": False,
                            "enabled": True,
                        })

        if result["failed_services"]:
            result["status"] = STATUS_CRITICAL
            result["message"] = f"Failed services: {', '.join(result['failed_services'])}"
        else:
            result["message"] = f"All {len(services)} services running"

        self._update_overall_status(result["status"])
        self.results["systemd"] = result
        return result

    # =========================================================================
    # Fail2ban Check
    # =========================================================================

    def check_fail2ban(self) -> dict:
        """Check fail2ban status and ban statistics."""
        self.logger.info("Checking fail2ban...")

        if not self.config.get("checks", {}).get("fail2ban", True):
            self.results["fail2ban"] = {"status": STATUS_OK, "skipped": True}
            return self.results["fail2ban"]

        result = {"status": STATUS_OK, "jails": [], "total_bans": 0, "message": ""}

        # Check if fail2ban-client is available
        if not shutil.which("fail2ban-client"):
            result["status"] = STATUS_UNKNOWN
            result["message"] = "fail2ban-client not available"
            self.results["fail2ban"] = result
            return result

        # Check fail2ban status
        rc, stdout, stderr = self._run_command(["sudo", "fail2ban-client", "status"])
        if rc != 0:
            result["status"] = STATUS_WARNING
            result["message"] = "Failed to get fail2ban status"
            self._update_overall_status(result["status"])
            self.results["fail2ban"] = result
            return result

        # Parse jail list
        jails = []
        for line in stdout.split("\n"):
            if "Jail list:" in line:
                jail_str = line.split(":", 1)[1].strip()
                jails = [j.strip() for j in jail_str.split(",") if j.strip()]
                break

        total_bans = 0
        for jail in jails:
            jail_info = {"name": jail, "currently_banned": 0, "total_banned": 0, "status": STATUS_OK}

            rc, stdout, _ = self._run_command(["sudo", "fail2ban-client", "status", jail])
            if rc == 0:
                for line in stdout.split("\n"):
                    if "Currently banned:" in line:
                        jail_info["currently_banned"] = int(line.split(":")[1].strip())
                    elif "Total banned:" in line:
                        jail_info["total_banned"] = int(line.split(":")[1].strip())
                        total_bans += jail_info["total_banned"]

            result["jails"].append(jail_info)

        result["total_bans"] = total_bans
        result["message"] = f"{len(jails)} jails active, {total_bans} total bans"

        self._update_overall_status(result["status"])
        self.results["fail2ban"] = result
        return result

    # =========================================================================
    # Network Connectivity Check
    # =========================================================================

    def check_network(self) -> dict:
        """Check network connectivity to external hosts."""
        self.logger.info("Checking network connectivity...")

        if not self.config.get("checks", {}).get("network", True):
            self.results["network"] = {"status": STATUS_OK, "skipped": True}
            return self.results["network"]

        result = {"status": STATUS_OK, "hosts": [], "message": ""}

        hosts = self.config.get("network", {}).get("check_hosts", [
            {"host": "8.8.8.8", "name": "Google DNS"},
            {"host": "1.1.1.1", "name": "Cloudflare DNS"},
        ])

        failed = []
        for host_config in hosts:
            host = host_config.get("host", "")
            name = host_config.get("name", host)

            host_result = {"name": name, "host": host, "status": STATUS_OK}

            rc, stdout, _ = self._run_command(["ping", "-c", "3", "-W", "5", host])
            if rc != 0:
                host_result["status"] = STATUS_CRITICAL
                failed.append(name)
            else:
                # Parse ping statistics
                for line in stdout.split("\n"):
                    if "min/avg/max" in line:
                        # Extract average latency
                        parts = line.split("=")[1].split("/")
                        if len(parts) >= 2:
                            host_result["avg_latency_ms"] = float(parts[1])

            result["hosts"].append(host_result)

        if failed:
            result["status"] = STATUS_CRITICAL
            result["message"] = f"Network unreachable: {', '.join(failed)}"
        else:
            result["message"] = "Network connectivity OK"

        self._update_overall_status(result["status"])
        self.results["network"] = result
        return result

    # =========================================================================
    # System Updates Check
    # =========================================================================

    def check_updates(self) -> dict:
        """Check for available system updates."""
        self.logger.info("Checking for updates...")

        if not self.config.get("checks", {}).get("updates", True):
            self.results["updates"] = {"status": STATUS_OK, "skipped": True}
            return self.results["updates"]

        result = {"status": STATUS_OK, "available": 0, "security": 0, "message": ""}

        # Detect package manager and check for updates
        if shutil.which("apt"):
            # Debian/Ubuntu
            rc, stdout, _ = self._run_command(["apt", "list", "--upgradable"])
            if rc == 0:
                lines = stdout.strip().split("\n")[1:]  # Skip "Listing..."
                result["available"] = len([l for l in lines if l.strip()])

                # Check for security updates
                rc, stdout, _ = self._run_command(["apt", "list", "--upgradable", "-a"])
                if rc == 0:
                    security_count = 0
                    for line in stdout.split("\n"):
                        if "security" in line.lower():
                            security_count += 1
                    result["security"] = security_count

        elif shutil.which("dnf"):
            # Fedora/RHEL
            rc, stdout, _ = self._run_command(["dnf", "check-update", "-q"])
            # dnf returns 100 if updates are available
            if rc in [0, 100]:
                lines = [l for l in stdout.strip().split("\n") if l.strip()]
                result["available"] = len(lines)

        thresholds = self.config.get("thresholds", {})
        warn_updates = thresholds.get("updates_warning", 10)
        crit_updates = thresholds.get("security_updates_critical", 1)

        if result["security"] >= crit_updates:
            result["status"] = STATUS_CRITICAL
            result["message"] = f"{result['security']} security updates available"
        elif result["available"] >= warn_updates:
            result["status"] = STATUS_WARNING
            result["message"] = f"{result['available']} updates available"
        elif result["available"] > 0:
            result["message"] = f"{result['available']} updates available"
        else:
            result["message"] = "System up to date"

        self._update_overall_status(result["status"])
        self.results["updates"] = result
        return result

    # =========================================================================
    # Security Checks
    # =========================================================================

    def check_ssh_logins(self) -> dict:
        """Check for failed SSH login attempts."""
        self.logger.info("Checking SSH login attempts...")

        if not self.config.get("checks", {}).get("ssh_logins", True):
            self.results["ssh_logins"] = {"status": STATUS_OK, "skipped": True}
            return self.results["ssh_logins"]

        result = {
            "status": STATUS_OK,
            "failed_attempts_24h": 0,
            "unique_ips": 0,
            "top_ips": [],
            "message": "",
        }

        # Check auth log for failed attempts (last 24 hours)
        auth_log = Path("/var/log/auth.log")
        if not auth_log.exists():
            auth_log = Path("/var/log/secure")  # RHEL/CentOS

        if auth_log.exists():
            # Use journalctl for more reliable results
            rc, stdout, _ = self._run_command([
                "journalctl", "-u", "ssh", "--since", "24 hours ago",
                "--no-pager", "-q"
            ])

            if rc == 0:
                failed_ips: dict[str, int] = {}
                for line in stdout.split("\n"):
                    if "Failed password" in line or "Invalid user" in line:
                        # Extract IP address
                        ip_match = re.search(r"from (\d+\.\d+\.\d+\.\d+)", line)
                        if ip_match:
                            ip = ip_match.group(1)
                            failed_ips[ip] = failed_ips.get(ip, 0) + 1

                result["failed_attempts_24h"] = sum(failed_ips.values())
                result["unique_ips"] = len(failed_ips)

                # Get top offending IPs
                sorted_ips = sorted(failed_ips.items(), key=lambda x: x[1], reverse=True)
                result["top_ips"] = [{"ip": ip, "attempts": count} for ip, count in sorted_ips[:5]]

        thresholds = self.config.get("thresholds", {})
        warn_attempts = thresholds.get("ssh_failed_warning", 50)
        crit_attempts = thresholds.get("ssh_failed_critical", 200)

        if result["failed_attempts_24h"] >= crit_attempts:
            result["status"] = STATUS_CRITICAL
            result["message"] = f"{result['failed_attempts_24h']} failed SSH attempts (24h)"
        elif result["failed_attempts_24h"] >= warn_attempts:
            result["status"] = STATUS_WARNING
            result["message"] = f"{result['failed_attempts_24h']} failed SSH attempts (24h)"
        else:
            result["message"] = f"{result['failed_attempts_24h']} failed SSH attempts (24h)"

        self._update_overall_status(result["status"])
        self.results["ssh_logins"] = result
        return result

    def check_kernel_errors(self) -> dict:
        """Check for kernel errors in dmesg."""
        self.logger.info("Checking kernel errors...")

        if not self.config.get("checks", {}).get("kernel_errors", True):
            self.results["kernel_errors"] = {"status": STATUS_OK, "skipped": True}
            return self.results["kernel_errors"]

        result = {"status": STATUS_OK, "errors": [], "warnings": [], "message": ""}

        rc, stdout, _ = self._run_command(["dmesg", "--level=err,crit,alert,emerg", "-T"])
        if rc == 0:
            errors = [line.strip() for line in stdout.split("\n") if line.strip()]
            result["errors"] = errors[-10:]  # Last 10 errors

            if len(errors) > 0:
                result["status"] = STATUS_WARNING
                result["message"] = f"{len(errors)} kernel errors found"
            else:
                result["message"] = "No kernel errors"

        self._update_overall_status(result["status"])
        self.results["kernel_errors"] = result
        return result

    # =========================================================================
    # Report Generation
    # =========================================================================

    def generate_html_report(self) -> str:
        """Generate HTML report with dark theme styling."""
        hostname = self.results.get("system_info", {}).get("hostname", "Unknown")
        timestamp = self.results.get("system_info", {}).get("timestamp", "")

        # Status colors
        status_colors = {
            STATUS_OK: "#10b981",      # Green
            STATUS_WARNING: "#f59e0b", # Amber
            STATUS_CRITICAL: "#ef4444", # Red
            STATUS_UNKNOWN: "#6b7280", # Gray
        }

        # Overall status badge
        overall_color = status_colors.get(self.overall_status, "#6b7280")
        overall_text = self.overall_status.upper()

        html_content = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Webserver Maintenance Report - {hostname}</title>
    <style>
        * {{ margin: 0; padding: 0; box-sizing: border-box; }}
        body {{
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;
            background: #111827;
            color: #e5e7eb;
            line-height: 1.6;
            padding: 20px;
        }}
        .container {{ max-width: 1200px; margin: 0 auto; }}
        h1, h2, h3 {{ color: #f9fafb; }}
        h1 {{ font-size: 1.875rem; margin-bottom: 0.5rem; }}
        h2 {{ font-size: 1.25rem; margin-bottom: 1rem; border-bottom: 1px solid #374151; padding-bottom: 0.5rem; }}
        .header {{
            background: #1f2937;
            border-radius: 8px;
            padding: 20px;
            margin-bottom: 20px;
            display: flex;
            justify-content: space-between;
            align-items: center;
            flex-wrap: wrap;
            gap: 10px;
        }}
        .header-info {{ flex: 1; }}
        .status-badge {{
            padding: 8px 16px;
            border-radius: 6px;
            font-weight: 600;
            font-size: 0.875rem;
            text-transform: uppercase;
        }}
        .status-ok {{ background: rgba(16, 185, 129, 0.2); color: #10b981; }}
        .status-warning {{ background: rgba(245, 158, 11, 0.2); color: #f59e0b; }}
        .status-critical {{ background: rgba(239, 68, 68, 0.2); color: #ef4444; }}
        .status-unknown {{ background: rgba(107, 114, 128, 0.2); color: #6b7280; }}
        .section {{
            background: #1f2937;
            border-radius: 8px;
            padding: 20px;
            margin-bottom: 20px;
        }}
        .section-header {{
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 1rem;
        }}
        .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(250px, 1fr)); gap: 15px; }}
        .card {{
            background: #374151;
            border-radius: 6px;
            padding: 15px;
        }}
        .card-title {{ font-size: 0.875rem; color: #9ca3af; margin-bottom: 0.5rem; }}
        .card-value {{ font-size: 1.5rem; font-weight: 600; }}
        .card-subtitle {{ font-size: 0.75rem; color: #6b7280; margin-top: 0.25rem; }}
        table {{
            width: 100%;
            border-collapse: collapse;
            margin-top: 10px;
        }}
        th, td {{
            padding: 10px 12px;
            text-align: left;
            border-bottom: 1px solid #374151;
        }}
        th {{
            background: #374151;
            font-weight: 600;
            font-size: 0.875rem;
            color: #9ca3af;
        }}
        tr:hover {{ background: rgba(55, 65, 81, 0.5); }}
        .progress-bar {{
            height: 8px;
            background: #374151;
            border-radius: 4px;
            overflow: hidden;
            margin-top: 5px;
        }}
        .progress-fill {{
            height: 100%;
            border-radius: 4px;
            transition: width 0.3s ease;
        }}
        .progress-ok {{ background: #10b981; }}
        .progress-warning {{ background: #f59e0b; }}
        .progress-critical {{ background: #ef4444; }}
        .status-dot {{
            display: inline-block;
            width: 8px;
            height: 8px;
            border-radius: 50%;
            margin-right: 8px;
        }}
        .dot-ok {{ background: #10b981; }}
        .dot-warning {{ background: #f59e0b; }}
        .dot-critical {{ background: #ef4444; }}
        .dot-unknown {{ background: #6b7280; }}
        .collapsible {{
            cursor: pointer;
            user-select: none;
        }}
        .collapsible::after {{
            content: ' [+]';
            font-size: 0.75rem;
            color: #6b7280;
        }}
        .collapsible.active::after {{ content: ' [-]'; }}
        .collapse-content {{
            max-height: 0;
            overflow: hidden;
            transition: max-height 0.3s ease;
        }}
        .collapse-content.show {{ max-height: 2000px; }}
        pre {{
            background: #111827;
            padding: 10px;
            border-radius: 4px;
            overflow-x: auto;
            font-size: 0.75rem;
            margin-top: 10px;
        }}
        .text-muted {{ color: #6b7280; }}
        .text-sm {{ font-size: 0.875rem; }}
        @media (max-width: 768px) {{
            .header {{ flex-direction: column; align-items: flex-start; }}
            .grid {{ grid-template-columns: 1fr; }}
        }}
    </style>
</head>
<body>
    <div class="container">
        <div class="header">
            <div class="header-info">
                <h1>Webserver Maintenance Report</h1>
                <p class="text-muted">{hostname} - {timestamp}</p>
            </div>
            <div class="status-badge status-{self.overall_status}">{overall_text}</div>
        </div>
"""

        # System Overview Section
        html_content += self._generate_system_overview_section()

        # Resource Usage Section
        html_content += self._generate_resource_section()

        # Docker Containers Section
        if "docker" in self.results and not self.results["docker"].get("skipped"):
            html_content += self._generate_docker_section()

        # Nginx Section
        if "nginx" in self.results and not self.results["nginx"].get("skipped"):
            html_content += self._generate_nginx_section()

        # SSL Certificates Section
        if "ssl" in self.results and not self.results["ssl"].get("skipped"):
            html_content += self._generate_ssl_section()

        # Database Section
        if "database" in self.results and not self.results["database"].get("skipped"):
            html_content += self._generate_database_section()

        # HTTP Endpoints Section
        if "http_endpoints" in self.results and not self.results["http_endpoints"].get("skipped"):
            html_content += self._generate_http_section()

        # Services Section
        if "systemd" in self.results and not self.results["systemd"].get("skipped"):
            html_content += self._generate_services_section()

        # Security Section
        html_content += self._generate_security_section()

        # Footer
        html_content += """
        <div class="section" style="text-align: center;">
            <p class="text-muted text-sm">Generated by Webserver Maintenance Script</p>
        </div>
    </div>
    <script>
        document.querySelectorAll('.collapsible').forEach(el => {
            el.addEventListener('click', () => {
                el.classList.toggle('active');
                const content = el.nextElementSibling;
                content.classList.toggle('show');
            });
        });
    </script>
</body>
</html>"""

        return html_content

    def _generate_system_overview_section(self) -> str:
        """Generate system overview section."""
        sys_info = self.results.get("system_info", {})

        return f"""
        <div class="section">
            <h2>System Overview</h2>
            <div class="grid">
                <div class="card">
                    <div class="card-title">Hostname</div>
                    <div class="card-value">{html_escape(sys_info.get('hostname', 'Unknown'))}</div>
                </div>
                <div class="card">
                    <div class="card-title">Operating System</div>
                    <div class="card-value text-sm">{html_escape(sys_info.get('os_release', 'Unknown'))}</div>
                </div>
                <div class="card">
                    <div class="card-title">Kernel</div>
                    <div class="card-value text-sm">{html_escape(sys_info.get('kernel', 'Unknown'))}</div>
                </div>
                <div class="card">
                    <div class="card-title">Uptime</div>
                    <div class="card-value text-sm">{html_escape(sys_info.get('uptime', 'Unknown'))}</div>
                </div>
            </div>
        </div>
"""

    def _generate_resource_section(self) -> str:
        """Generate resource usage section."""
        cpu = self.results.get("cpu_load", {})
        mem = self.results.get("memory", {})
        disk = self.results.get("disk_space", {})
        temp = self.results.get("temperatures", {})

        # CPU card
        cpu_count = cpu.get("cpu_count", 1)
        load_5 = cpu.get("load_5", 0)
        cpu_pct = min(100, (load_5 / cpu_count) * 100)
        cpu_status = cpu.get("status", STATUS_OK)

        # Memory card
        ram = mem.get("ram", {})
        mem_pct = ram.get("percent", 0)
        mem_status = mem.get("status", STATUS_OK)

        # Temperature card
        max_temp = temp.get("max_temp", 0)
        temp_status = temp.get("status", STATUS_OK)

        html = f"""
        <div class="section">
            <h2>Resource Usage</h2>
            <div class="grid">
                <div class="card">
                    <div class="card-title">CPU Load (5m avg)</div>
                    <div class="card-value">
                        <span class="status-dot dot-{cpu_status}"></span>
                        {load_5:.2f}
                    </div>
                    <div class="card-subtitle">{cpu_count} cores</div>
                    <div class="progress-bar">
                        <div class="progress-fill progress-{cpu_status}" style="width: {cpu_pct:.0f}%"></div>
                    </div>
                </div>
                <div class="card">
                    <div class="card-title">Memory Usage</div>
                    <div class="card-value">
                        <span class="status-dot dot-{mem_status}"></span>
                        {mem_pct:.1f}%
                    </div>
                    <div class="card-subtitle">{ram.get('used_gb', 0):.1f} / {ram.get('total_gb', 0):.1f} GB</div>
                    <div class="progress-bar">
                        <div class="progress-fill progress-{mem_status}" style="width: {mem_pct:.0f}%"></div>
                    </div>
                </div>
"""

        if not temp.get("skipped"):
            html += f"""
                <div class="card">
                    <div class="card-title">Max Temperature</div>
                    <div class="card-value">
                        <span class="status-dot dot-{temp_status}"></span>
                        {max_temp:.1f}C
                    </div>
                </div>
"""

        html += """
            </div>
"""

        # Disk usage table
        if disk.get("filesystems"):
            html += """
            <h3 style="margin-top: 20px; margin-bottom: 10px;">Disk Usage</h3>
            <table>
                <thead>
                    <tr>
                        <th>Mount Point</th>
                        <th>Size</th>
                        <th>Used</th>
                        <th>Available</th>
                        <th>Usage</th>
                    </tr>
                </thead>
                <tbody>
"""
            for fs in disk["filesystems"]:
                fs_status = fs.get("status", STATUS_OK)
                html += f"""
                    <tr>
                        <td><span class="status-dot dot-{fs_status}"></span>{html_escape(fs.get('mount', ''))}</td>
                        <td>{html_escape(fs.get('size', ''))}</td>
                        <td>{html_escape(fs.get('used', ''))}</td>
                        <td>{html_escape(fs.get('available', ''))}</td>
                        <td>
                            <div style="display: flex; align-items: center; gap: 10px;">
                                <div class="progress-bar" style="flex: 1; min-width: 100px;">
                                    <div class="progress-fill progress-{fs_status}" style="width: {fs.get('percent', 0)}%"></div>
                                </div>
                                <span>{fs.get('percent', 0)}%</span>
                            </div>
                        </td>
                    </tr>
"""
            html += """
                </tbody>
            </table>
"""

        html += """
        </div>
"""
        return html

    def _generate_docker_section(self) -> str:
        """Generate Docker containers section."""
        docker = self.results.get("docker", {})
        containers = docker.get("containers", [])
        status = docker.get("status", STATUS_OK)

        html = f"""
        <div class="section">
            <div class="section-header">
                <h2>Docker Containers</h2>
                <span class="status-badge status-{status}">{docker.get('message', '')}</span>
            </div>
            <table>
                <thead>
                    <tr>
                        <th>Container</th>
                        <th>Status</th>
                        <th>Image</th>
                        <th>CPU</th>
                        <th>Memory</th>
                        <th>Network I/O</th>
                    </tr>
                </thead>
                <tbody>
"""
        for container in containers:
            health = container.get("health", STATUS_OK)
            stats = container.get("stats", {})
            html += f"""
                    <tr>
                        <td><span class="status-dot dot-{health}"></span>{html_escape(container.get('name', ''))}</td>
                        <td>{html_escape(container.get('status', ''))}</td>
                        <td class="text-sm">{html_escape(container.get('image', ''))}</td>
                        <td>{html_escape(stats.get('cpu', '-'))}</td>
                        <td>{html_escape(stats.get('memory', '-'))}</td>
                        <td class="text-sm">{html_escape(stats.get('net_io', '-'))}</td>
                    </tr>
"""
        html += """
                </tbody>
            </table>
        </div>
"""
        return html

    def _generate_nginx_section(self) -> str:
        """Generate Nginx section."""
        nginx = self.results.get("nginx", {})
        details = nginx.get("details", {})
        status = nginx.get("status", STATUS_OK)

        html = f"""
        <div class="section">
            <div class="section-header">
                <h2>Nginx</h2>
                <span class="status-badge status-{status}">{nginx.get('message', '')}</span>
            </div>
            <div class="grid">
                <div class="card">
                    <div class="card-title">Service Status</div>
                    <div class="card-value text-sm">{'Active' if details.get('service_active') else 'Inactive'}</div>
                </div>
                <div class="card">
                    <div class="card-title">Config Valid</div>
                    <div class="card-value text-sm">{'Yes' if details.get('config_valid') else 'No'}</div>
                </div>
"""
        if details.get("active_connections") is not None:
            html += f"""
                <div class="card">
                    <div class="card-title">Active Connections</div>
                    <div class="card-value">{details.get('active_connections', 0)}</div>
                </div>
"""
        if details.get("recent_errors") is not None:
            html += f"""
                <div class="card">
                    <div class="card-title">Recent Errors</div>
                    <div class="card-value">{details.get('recent_errors', 0)}</div>
                </div>
"""
        html += """
            </div>
"""

        if details.get("last_errors"):
            html += """
            <h3 class="collapsible" style="margin-top: 15px;">Recent Error Logs</h3>
            <div class="collapse-content">
                <pre>"""
            for error in details.get("last_errors", []):
                html += html_escape(error) + "\n"
            html += """</pre>
            </div>
"""

        html += """
        </div>
"""
        return html

    def _generate_ssl_section(self) -> str:
        """Generate SSL certificates section."""
        ssl = self.results.get("ssl", {})
        certs = ssl.get("certificates", [])
        status = ssl.get("status", STATUS_OK)

        html = f"""
        <div class="section">
            <div class="section-header">
                <h2>SSL Certificates</h2>
                <span class="status-badge status-{status}">{ssl.get('message', '')}</span>
            </div>
            <table>
                <thead>
                    <tr>
                        <th>Domain</th>
                        <th>Expiry Date</th>
                        <th>Days Until Expiry</th>
                    </tr>
                </thead>
                <tbody>
"""
        for cert in certs:
            cert_status = cert.get("status", STATUS_OK)
            html += f"""
                    <tr>
                        <td><span class="status-dot dot-{cert_status}"></span>{html_escape(cert.get('domain', ''))}</td>
                        <td>{html_escape(cert.get('expiry_date', cert.get('error', 'Unknown')))}</td>
                        <td>{cert.get('days_until_expiry', '-')}</td>
                    </tr>
"""
        html += """
                </tbody>
            </table>
        </div>
"""
        return html

    def _generate_database_section(self) -> str:
        """Generate database section."""
        db = self.results.get("database", {})
        details = db.get("details", {})
        status = db.get("status", STATUS_OK)

        html = f"""
        <div class="section">
            <div class="section-header">
                <h2>PostgreSQL Database</h2>
                <span class="status-badge status-{status}">{db.get('message', '')}</span>
            </div>
            <div class="grid">
                <div class="card">
                    <div class="card-title">Connection</div>
                    <div class="card-value text-sm">{details.get('connection', 'Unknown')}</div>
                </div>
                <div class="card">
                    <div class="card-title">Database Size</div>
                    <div class="card-value text-sm">{details.get('size', 'Unknown')}</div>
                </div>
                <div class="card">
                    <div class="card-title">Active Connections</div>
                    <div class="card-value">{details.get('active_connections', 0)}</div>
                </div>
                <div class="card">
                    <div class="card-title">Long-Running Queries</div>
                    <div class="card-value">{details.get('long_running_queries', 0)}</div>
                </div>
            </div>
        </div>
"""
        return html

    def _generate_http_section(self) -> str:
        """Generate HTTP endpoints section."""
        http = self.results.get("http_endpoints", {})
        endpoints = http.get("endpoints", [])
        status = http.get("status", STATUS_OK)

        html = f"""
        <div class="section">
            <div class="section-header">
                <h2>HTTP Endpoints</h2>
                <span class="status-badge status-{status}">{http.get('message', '')}</span>
            </div>
            <table>
                <thead>
                    <tr>
                        <th>Endpoint</th>
                        <th>URL</th>
                        <th>HTTP Code</th>
                        <th>Response Time</th>
                    </tr>
                </thead>
                <tbody>
"""
        for ep in endpoints:
            ep_status = ep.get("status", STATUS_OK)
            html += f"""
                    <tr>
                        <td><span class="status-dot dot-{ep_status}"></span>{html_escape(ep.get('name', ''))}</td>
                        <td class="text-sm">{html_escape(ep.get('url', ''))}</td>
                        <td>{ep.get('http_code', ep.get('error', '-'))}</td>
                        <td>{ep.get('response_time_ms', '-')} ms</td>
                    </tr>
"""
        html += """
                </tbody>
            </table>
        </div>
"""
        return html

    def _generate_services_section(self) -> str:
        """Generate systemd services section."""
        systemd = self.results.get("systemd", {})
        services = systemd.get("services", [])
        status = systemd.get("status", STATUS_OK)

        # Add fail2ban info
        f2b = self.results.get("fail2ban", {})

        html = f"""
        <div class="section">
            <div class="section-header">
                <h2>Systemd Services</h2>
                <span class="status-badge status-{status}">{systemd.get('message', '')}</span>
            </div>
            <table>
                <thead>
                    <tr>
                        <th>Service</th>
                        <th>Active</th>
                        <th>Enabled</th>
                    </tr>
                </thead>
                <tbody>
"""
        for svc in services:
            svc_status = svc.get("status", STATUS_OK)
            html += f"""
                    <tr>
                        <td><span class="status-dot dot-{svc_status}"></span>{html_escape(svc.get('name', ''))}</td>
                        <td>{'Yes' if svc.get('active') else 'No'}</td>
                        <td>{'Yes' if svc.get('enabled') else 'No'}</td>
                    </tr>
"""
        html += """
                </tbody>
            </table>
"""

        # Fail2ban info
        if f2b and not f2b.get("skipped"):
            html += f"""
            <h3 style="margin-top: 20px; margin-bottom: 10px;">Fail2ban Status</h3>
            <div class="grid">
                <div class="card">
                    <div class="card-title">Active Jails</div>
                    <div class="card-value">{len(f2b.get('jails', []))}</div>
                </div>
                <div class="card">
                    <div class="card-title">Total Bans</div>
                    <div class="card-value">{f2b.get('total_bans', 0)}</div>
                </div>
            </div>
"""
            if f2b.get("jails"):
                html += """
            <table style="margin-top: 10px;">
                <thead>
                    <tr>
                        <th>Jail</th>
                        <th>Currently Banned</th>
                        <th>Total Banned</th>
                    </tr>
                </thead>
                <tbody>
"""
                for jail in f2b.get("jails", []):
                    html += f"""
                    <tr>
                        <td>{html_escape(jail.get('name', ''))}</td>
                        <td>{jail.get('currently_banned', 0)}</td>
                        <td>{jail.get('total_banned', 0)}</td>
                    </tr>
"""
                html += """
                </tbody>
            </table>
"""

        html += """
        </div>
"""
        return html

    def _generate_security_section(self) -> str:
        """Generate security section."""
        ssh = self.results.get("ssh_logins", {})
        updates = self.results.get("updates", {})
        kernel = self.results.get("kernel_errors", {})
        network = self.results.get("network", {})

        html = """
        <div class="section">
            <h2>Security &amp; Updates</h2>
            <div class="grid">
"""

        # SSH attempts
        if ssh and not ssh.get("skipped"):
            ssh_status = ssh.get("status", STATUS_OK)
            html += f"""
                <div class="card">
                    <div class="card-title">Failed SSH Attempts (24h)</div>
                    <div class="card-value">
                        <span class="status-dot dot-{ssh_status}"></span>
                        {ssh.get('failed_attempts_24h', 0)}
                    </div>
                    <div class="card-subtitle">From {ssh.get('unique_ips', 0)} unique IPs</div>
                </div>
"""

        # Updates
        if updates and not updates.get("skipped"):
            updates_status = updates.get("status", STATUS_OK)
            html += f"""
                <div class="card">
                    <div class="card-title">Available Updates</div>
                    <div class="card-value">
                        <span class="status-dot dot-{updates_status}"></span>
                        {updates.get('available', 0)}
                    </div>
                    <div class="card-subtitle">{updates.get('security', 0)} security updates</div>
                </div>
"""

        # Network
        if network and not network.get("skipped"):
            network_status = network.get("status", STATUS_OK)
            html += f"""
                <div class="card">
                    <div class="card-title">Network Connectivity</div>
                    <div class="card-value">
                        <span class="status-dot dot-{network_status}"></span>
                        {network.get('message', '')}
                    </div>
                </div>
"""

        html += """
            </div>
"""

        # Top SSH offenders
        if ssh.get("top_ips"):
            html += """
            <h3 class="collapsible" style="margin-top: 15px;">Top SSH Offenders</h3>
            <div class="collapse-content">
                <table>
                    <thead>
                        <tr>
                            <th>IP Address</th>
                            <th>Attempts</th>
                        </tr>
                    </thead>
                    <tbody>
"""
            for ip_info in ssh.get("top_ips", []):
                html += f"""
                        <tr>
                            <td>{html_escape(ip_info.get('ip', ''))}</td>
                            <td>{ip_info.get('attempts', 0)}</td>
                        </tr>
"""
            html += """
                    </tbody>
                </table>
            </div>
"""

        # Kernel errors
        if kernel and not kernel.get("skipped") and kernel.get("errors"):
            html += """
            <h3 class="collapsible" style="margin-top: 15px;">Kernel Errors</h3>
            <div class="collapse-content">
                <pre>"""
            for error in kernel.get("errors", []):
                html += html_escape(error) + "\n"
            html += """</pre>
            </div>
"""

        html += """
        </div>
"""
        return html

    def save_report(self, html_content: str) -> Path:
        """Save HTML report to file."""
        REPORT_DIR.mkdir(parents=True, exist_ok=True)

        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        hostname = self.results.get("system_info", {}).get("hostname", "unknown")
        report_path = REPORT_DIR / f"report_{hostname}_{timestamp}.html"

        with open(report_path, "w") as f:
            f.write(html_content)

        self.logger.info(f"Report saved: {report_path}")
        return report_path

    # =========================================================================
    # Email Delivery
    # =========================================================================

    def send_email(self, html_content: str) -> bool:
        """Send report via email."""
        email_enabled = os.environ.get("WEB_EMAIL_ENABLED", "false").lower() == "true"
        if not email_enabled:
            self.logger.info("Email notifications disabled")
            return False

        smtp_host = os.environ.get("WEB_SMTP_HOST", "")
        smtp_port = int(os.environ.get("WEB_SMTP_PORT", "587"))
        smtp_user = os.environ.get("WEB_SMTP_USER", "")
        smtp_password = os.environ.get("WEB_SMTP_PASSWORD", "")
        email_from = os.environ.get("WEB_EMAIL_FROM", smtp_user)
        email_to = os.environ.get("WEB_EMAIL_TO", "")
        subject_prefix = os.environ.get("WEB_EMAIL_SUBJECT_PREFIX", "[WebMaintenance]")

        if not all([smtp_host, smtp_user, smtp_password, email_to]):
            self.logger.warning("Email configuration incomplete")
            return False

        hostname = self.results.get("system_info", {}).get("hostname", "Unknown")
        status_text = self.overall_status.upper()
        subject = f"{subject_prefix} {hostname} - {status_text}"

        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = email_from
        msg["To"] = email_to

        # Plain text fallback
        text_content = f"""
Webserver Maintenance Report
Host: {hostname}
Status: {status_text}
Time: {datetime.datetime.now().isoformat()}

Please view the HTML version for full details.
"""

        msg.attach(MIMEText(text_content, "plain"))
        msg.attach(MIMEText(html_content, "html"))

        try:
            with smtplib.SMTP(smtp_host, smtp_port) as server:
                server.starttls()
                server.login(smtp_user, smtp_password)
                server.sendmail(email_from, email_to.split(","), msg.as_string())

            self.logger.info(f"Email sent to {email_to}")
            return True

        except Exception as e:
            self.logger.error(f"Failed to send email: {e}")
            return False

    # =========================================================================
    # Main Execution
    # =========================================================================

    def run(self) -> int:
        """Run all maintenance checks and generate report."""
        self.logger.info("Starting webserver maintenance checks...")

        # System checks
        self.check_system_info()
        self.check_cpu_load()
        self.check_memory()
        self.check_disk_space()
        self.check_temperatures()

        # Webserver-specific checks
        self.check_docker_containers()
        self.check_nginx()
        self.check_ssl_certificates()
        self.check_database()
        self.check_http_endpoints()

        # Services checks
        self.check_systemd_services()
        self.check_fail2ban()

        # Network and security checks
        self.check_network()
        self.check_updates()
        self.check_ssh_logins()
        self.check_kernel_errors()

        # Generate and save report
        html_report = self.generate_html_report()
        report_path = self.save_report(html_report)

        # Send email notification
        self.send_email(html_report)

        # Log summary
        self.logger.info(f"Maintenance complete. Overall status: {self.overall_status.upper()}")
        self.logger.info(f"Report: {report_path}")

        # Return exit code based on status
        if self.overall_status == STATUS_CRITICAL:
            return EXIT_CRITICAL
        elif self.overall_status == STATUS_WARNING:
            return EXIT_WARNING
        else:
            return EXIT_OK


def main():
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description="Webserver Maintenance Script",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG,
        help=f"Path to config file (default: {DEFAULT_CONFIG})",
    )
    args = parser.parse_args()

    maintenance = WebserverMaintenance(args.config)
    exit_code = maintenance.run()
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
