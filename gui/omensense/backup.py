"""Backup & Restore for MyOmen — Export/import profiles, settings, and configurations."""

from __future__ import annotations

import json
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Optional

from PySide6 import QtCore


class BackupManager(QtCore.QObject):
    """Export/import MyOmen configurations."""

    backup_completed = QtCore.Signal(str)  # path
    restore_completed = QtCore.Signal(bool, str)  # success, message
    error_occurred = QtCore.Signal(str)

    def __init__(self):
        super().__init__()
        self._config_dir = Path.home() / ".config" / "myomen"
        self._backup_dir = Path.home() / "MyOmen Backups"

    # -------------------------------------------------------------------- paths

    def _get_backup_path(self, name: Optional[str] = None) -> Path:
        self._backup_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        filename = f"MyOmen-Backup-{timestamp}"
        if name:
            filename += f"-{name}"
        filename += ".myomen"
        return self._backup_dir / filename

    # -------------------------------------------------------------------- backup

    def create_backup(self, name: Optional[str] = None, include_profiles: bool = True,
                      include_settings: bool = True, include_gpu: bool = True,
                      include_battery: bool = True, include_scheduler: bool = True) -> Optional[str]:
        """Create a backup archive. Returns path or error message."""
        backup_path = self._get_backup_path(name)

        try:
            with zipfile.ZipFile(backup_path, 'w', zipfile.ZIP_DEFLATED) as zf:
                # Metadata
                meta = {
                    "version": "1.0",
                    "created": datetime.now().isoformat(),
                    "app": "MyOmen",
                    "includes": {
                        "profiles": include_profiles,
                        "settings": include_settings,
                        "gpu": include_gpu,
                        "battery": include_battery,
                        "scheduler": include_scheduler,
                    }
                }
                zf.writestr("metadata.json", json.dumps(meta, indent=2))

                # Profiles
                if include_profiles:
                    self._add_profiles(zf)

                # Settings
                if include_settings:
                    self._add_settings(zf)

                # GPU
                if include_gpu:
                    self._add_gpu(zf)

                # Battery
                if include_battery:
                    self._add_battery(zf)

                # Scheduler
                if include_scheduler:
                    self._add_scheduler(zf)

            self.backup_completed.emit(str(backup_path))
            return str(backup_path)

        except Exception as e:
            err = f"Backup failed: {e}"
            self.error_occurred.emit(err)
            return err

    def _add_profiles(self, zf: zipfile.ZipFile):
        from . import state
        profiles = {}
        for name in state.names():
            profiles[name] = state.get(name)
        zf.writestr("profiles.json", json.dumps(profiles, indent=2))

    def _add_settings(self, zf: zipfile.ZipFile):
        from . import state
        zf.writestr("settings.json", json.dumps(state.settings(), indent=2))

    def _add_gpu(self, zf: zipfile.ZipFile):
        from . import state
        gpu_state = state.settings().get("gpu", {})
        zf.writestr("gpu.json", json.dumps(gpu_state, indent=2))

    def _add_battery(self, zf: zipfile.ZipFile):
        from . import state
        bat_state = state.settings().get("battery", {})
        zf.writestr("battery.json", json.dumps(bat_state, indent=2))

    def _add_scheduler(self, zf: zipfile.ZipFile):
        sched_path = Path.home() / ".config" / "myomen" / "scheduler.json"
        if sched_path.exists():
            zf.write(sched_path, "scheduler.json")

    # -------------------------------------------------------------------- restore

    def restore_backup(self, backup_path: str, restore_profiles: bool = True,
                       restore_settings: bool = True, restore_gpu: bool = True,
                       restore_battery: bool = True, restore_scheduler: bool = True) -> tuple[bool, str]:
        """Restore from backup archive. Returns (success, message)."""
        path = Path(backup_path)
        if not path.exists():
            return False, "Backup file not found"

        try:
            with zipfile.ZipFile(path, 'r') as zf:
                # Read metadata
                meta = {}
                if "metadata.json" in zf.namelist():
                    meta = json.loads(zf.read("metadata.json"))

                # Profiles
                if restore_profiles and "profiles.json" in zf.namelist():
                    profiles = json.loads(zf.read("profiles.json"))
                    from . import state
                    for name, data in profiles.items():
                        state.remember(name, data)

                # Settings
                if restore_settings and "settings.json" in zf.namelist():
                    settings = json.loads(zf.read("settings.json"))
                    from . import state
                    for key, value in settings.items():
                        state.set_setting(key, value)

                # GPU
                if restore_gpu and "gpu.json" in zf.namelist():
                    gpu_state = json.loads(zf.read("gpu.json"))
                    from . import state, config
                    state.set_setting("gpu", gpu_state)
                    config.save_gpu(gpu_state)

                # Battery
                if restore_battery and "battery.json" in zf.namelist():
                    bat_state = json.loads(zf.read("battery.json"))
                    from . import state, config
                    state.set_setting("battery", bat_state)
                    config.save_battery(bat_state)

                # Scheduler
                if restore_scheduler and "scheduler.json" in zf.namelist():
                    sched_data = zf.read("scheduler.json")
                    sched_path = Path.home() / ".config" / "myomen" / "scheduler.json"
                    sched_path.parent.mkdir(parents=True, exist_ok=True)
                    sched_path.write_bytes(sched_data)
                    from . import scheduler
                    scheduler()._load_rules()

            msg = f"Restored from {path.name}"
            self.restore_completed.emit(True, msg)
            return True, msg

        except Exception as e:
            err = f"Restore failed: {e}"
            self.error_occurred.emit(err)
            self.restore_completed.emit(False, err)
            return False, err

    # -------------------------------------------------------------------- list backups

    def list_backups(self) -> list[dict]:
        """List available backups with metadata."""
        backups = []
        for f in sorted(self._backup_dir.glob("*.myomen"), reverse=True):
            try:
                with zipfile.ZipFile(f, 'r') as zf:
                    meta = {}
                    if "metadata.json" in zf.namelist():
                        meta = json.loads(zf.read("metadata.json"))
                    backups.append({
                        "path": str(f),
                        "name": f.stem,
                        "size": f.stat().st_size,
                        "created": meta.get("created", ""),
                        "version": meta.get("version", "1.0"),
                        "includes": meta.get("includes", {}),
                    })
            except Exception:
                pass
        return backups


# Global instance
_backup_manager: Optional[BackupManager] = None


def backup_manager() -> BackupManager:
    global _backup_manager
    if _backup_manager is None:
        _backup_manager = BackupManager()
    return _backup_manager
