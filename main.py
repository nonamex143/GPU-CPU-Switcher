from PyQt6.QtGui import QIcon, QGuiApplication
from PyQt6.QtCore import QSettings, QTimer, Qt
import sys
import os
import re
import shlex
import configparser
import json
import subprocess
import hashlib

from PyQt6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QLabel,
    QComboBox, QLineEdit, QPushButton, QFileDialog,
    QMessageBox, QDialog, QHBoxLayout, QCheckBox, QInputDialog, QListWidget
)


def detect_gpus():
    result = subprocess.run(
        ["lspci", "-D", "-nn"],
        capture_output=True, text=True
    )

    cards = []

    for line in result.stdout.splitlines():
        parts = line.split(maxsplit=1)
        if len(parts) != 2:
            continue

        address, description = parts

        if not any(x in description for x in (
            "VGA compatible controller",
            "3D controller",
            "Display controller"
        )):
            continue

        if "NVIDIA" in description.upper():
            vendor = "NVIDIA"
        elif "INTEL" in description.upper():
            vendor = "Intel"
        elif "AMD" in description.upper() or "ATI" in description.upper():
            vendor = "AMD"
        else:
            vendor = "OTHER"

        pci = "pci-" + re.sub(r"[:.]", "_", address)
        name = description.split(": ", 1)[-1]

        cards.append({
            "label": f"{name} ({address})",
            "vendor": vendor,
            "pci": pci
        })

    return cards


def get_renderer(env):
    try:
        result = subprocess.run(
            ["glxinfo", "-B"],
            capture_output=True,
            text=True,
            env=env,
            timeout=12
        )
    except FileNotFoundError:
        return None, "Не найден glxinfo. Нужен пакет mesa-utils."
    except subprocess.TimeoutExpired:
        return None, "Проверка видеокарты превысила время ожидания."

    match = re.search(
        r"OpenGL renderer string:\s*(.+)",
        result.stdout
    )

    if not match:
        return None, result.stderr.strip() or "Не удалось определить GPU."

    return match.group(1).strip(), None


def renderer_matches(vendor, renderer):
    name = renderer.lower()

    if vendor == "Intel":
        return "intel" in name

    if vendor == "NVIDIA":
        return (
            any(x in name for x in (
                "nvidia", "nouveau", "geforce", "gt218"
            ))
            or bool(re.search(r"\bnv[a-z0-9]{2,}\b", name))
        )

    return False



def show_notice(title, color, details=""):
    box = QMessageBox()
    box.setWindowTitle("GPU-CPU Switcher")
    box.setText(
        f'<span style="color:{color}; font-size:18pt; '
        f'font-weight:bold">{title}</span>'
    )
    if details:
        box.setInformativeText(details)
    box.setStandardButtons(QMessageBox.StandardButton.Ok)
    box.exec()




class SettingsDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.Window)
        self.parent_window = parent
        self.setWindowTitle("GPU SWITCHER — НАСТРОЙКИ")
        self.setMinimumSize(520, 530)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 24, 26, 24)
        layout.setSpacing(12)

        title = QLabel("НАСТРОЙКИ")
        title.setObjectName("sectionTitle")
        layout.addWidget(title)

        layout.addWidget(QLabel("ВНЕШНИЙ ВИД"))
        self.theme = QComboBox()
        self.theme.addItem("Киберпанк", "cyberpunk")
        self.theme.addItem("Неоновый киберпанк", "neon")
        self.theme.setCurrentIndex(
            max(0, self.theme.findData(
                parent.settings.value("theme", "cyberpunk")
            ))
        )
        self.theme.currentIndexChanged.connect(self.save)
        layout.addWidget(self.theme)

        layout.addWidget(QLabel("ДОПОЛНИТЕЛЬНЫЕ ФУНКЦИИ"))
        self.fps = QCheckBox("Показывать счётчик FPS (MangoHud)")
        self.fps.setChecked(
            parent.settings.value("show_fps", False, type=bool)
        )
        self.fps.toggled.connect(self.save)
        layout.addWidget(self.fps)

        layout.addWidget(QLabel("ПОСТОЯННЫЕ ПРОФИЛИ NVIDIA"))
        layout.addWidget(QLabel(
            "Выбери приложение, чтобы оно всегда запускалось на NVIDIA."
        ))

        self.profile_app = QComboBox()
        for i in range(parent.app_selector.count()):
            name = parent.app_selector.itemText(i)
            command = parent.app_selector.itemData(i)
            path = parent.app_selector.itemData(
                i, Qt.ItemDataRole.UserRole + 1
            )
            if command:
                self.profile_app.addItem(name, command)
                self.profile_app.setItemData(
                    self.profile_app.count() - 1,
                    path,
                    Qt.ItemDataRole.UserRole + 1
                )

        layout.addWidget(self.profile_app)

        buttons = QHBoxLayout()

        apply_button = QPushButton("＋ ПРИМЕНИТЬ")
        apply_button.clicked.connect(self.apply_profile)
        buttons.addWidget(apply_button)

        remove_button = QPushButton("УДАЛИТЬ")
        remove_button.clicked.connect(self.remove_profile)
        buttons.addWidget(remove_button)

        layout.addLayout(buttons)

        layout.addWidget(QLabel("СОХРАНЁННЫЕ ПРОФИЛИ"))
        self.profile_list = QListWidget()
        layout.addWidget(self.profile_list)

        self.refresh_profiles()

        note = QLabel("Профили сохраняются автоматически.")
        note.setObjectName("muted")
        layout.addWidget(note)

        close = QPushButton("ЗАКРЫТЬ")
        close.clicked.connect(self.accept)
        layout.addWidget(close)

    def save(self):
        self.parent_window.settings.setValue(
            "theme", self.theme.currentData()
        )
        self.parent_window.settings.setValue(
            "show_fps", self.fps.isChecked()
        )
        self.parent_window.apply_theme()

    def refresh_profiles(self):
        self.profile_list.clear()
        profiles = self.parent_window.get_gpu_profiles()

        for profile in profiles:
            item = __import__("PyQt6.QtWidgets", fromlist=["QListWidgetItem"]).QListWidgetItem(
                profile["name"] + "  —  NVIDIA"
            )
            item.setData(Qt.ItemDataRole.UserRole, profile["id"])
            self.profile_list.addItem(item)

    def apply_profile(self):
        name = self.profile_app.currentText()
        command = self.profile_app.currentData()
        desktop_path = self.profile_app.currentData(
            Qt.ItemDataRole.UserRole + 1
        )

        if not command:
            QMessageBox.warning(self, "Профили", "Выбери приложение.")
            return

        try:
            self.parent_window.create_gpu_profile(
                name, command, desktop_path
            )
            self.refresh_profiles()
            QMessageBox.information(
                self, "GPU-CPU Switcher",
                f"Оригинальный ярлык {name} настроен на NVIDIA."
            )
        except Exception as e:
            QMessageBox.critical(self, "Ошибка", str(e))

    def remove_profile(self):
        item = self.profile_list.currentItem()

        if not item:
            QMessageBox.warning(
                self, "Профили", "Сначала выбери профиль."
            )
            return

        profile_id = item.data(Qt.ItemDataRole.UserRole)

        self.parent_window.remove_gpu_profile(profile_id)
        self.refresh_profiles()



def scan_apps():
    apps = {}
    data_home = os.environ.get(
        "XDG_DATA_HOME", os.path.expanduser("~/.local/share")
    )
    data_dirs = os.environ.get(
        "XDG_DATA_DIRS", "/usr/local/share:/usr/share"
    ).split(":")
    roots = [os.path.join(data_home, "applications")]
    roots += [os.path.join(d, "applications") for d in data_dirs]

    for root in roots:
        if not os.path.isdir(root):
            continue
        for folder, _, files in os.walk(root):
            for filename in files:
                if not filename.endswith(".desktop"):
                    continue
                if filename.startswith("gpu-cpu-switcher-"):
                    continue
                path = os.path.join(folder, filename)
                try:
                    cfg = configparser.ConfigParser(
                        interpolation=None, strict=False
                    )
                    cfg.read(path, encoding="utf-8")
                    entry = cfg["Desktop Entry"]
                    if entry.get("Type") != "Application":
                        continue
                    if entry.getboolean("Hidden", fallback=False):
                        continue
                    if entry.getboolean("NoDisplay", fallback=False):
                        continue
                    categories = set(
                        entry.get("Categories", "").split(";")
                    )
                    if categories.intersection({
                        "Settings", "System", "PackageManager",
                        "Screensaver"
                    }):
                        continue
                    name = entry.get("Name", "").strip()
                    command = re.sub(
                        r"%[fFuUdDnNickvm]", "",
                        entry.get("Exec", "")
                    ).replace("%%", "%").strip()
                    if name and command and name != "GPU-CPU Switcher":
                        apps.setdefault(name, (command, path))
                except Exception:
                    pass

    return [
        (name, command, path)
        for name, (command, path) in sorted(
            apps.items(), key=lambda item: item[0].lower()
        )
    ]


class GPUSwitcher(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("GPU-CPU Switcher")
        self.setWindowIcon(QIcon(os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.png")))
        self.setMinimumSize(560, 680)
        self.resize(620, 760)

        self.settings = QSettings("GPU-Switcher", "GPU-Switcher")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(15)

        top = QHBoxLayout()
        brand = QLabel("GPU")
        brand.setObjectName("brandGPU")
        switcher = QLabel("SWITCHER")
        switcher.setObjectName("brandSwitcher")
        top.addWidget(brand)
        top.addWidget(switcher)
        top.addStretch()

        gear = QPushButton("⚙")
        gear.setObjectName("gearButton")
        gear.setFixedSize(48, 44)
        gear.setToolTip("Настройки")
        gear.clicked.connect(self.open_settings)
        top.addWidget(gear)
        layout.addLayout(top)

        subtitle = QLabel("INTELLIGENT GRAPHICS CONTROL")
        subtitle.setObjectName("muted")
        layout.addWidget(subtitle)

        layout.addWidget(self.section_label("01  /  ВЫБОР ВИДЕОКАРТЫ"))
        self.gpus = QComboBox()
        detected = detect_gpus()
        for card in detected:
            self.gpus.addItem(card["label"], card)
        for i, card in enumerate(detected):
            if card["vendor"] == "NVIDIA" or (card["vendor"] == "AMD" and "RX" in card["label"].upper()) or (card["vendor"] == "Intel" and "ARC" in card["label"].upper()):
                self.gpus.setCurrentIndex(i)
                break
        self.gpus.hide()

        self.gpu_cards_layout = QHBoxLayout()
        self.gpu_cards_layout.setSpacing(12)
        self.gpu_buttons = []
        if detected:
            for i, card in enumerate(detected):
                button = QPushButton(
                    f"{card['vendor'].upper()} GPU\n{card['label'].split(' (')[0]}"
                )
                button.setObjectName("gpuCard")
                button.setCheckable(True)
                button.setMinimumHeight(100)
                button.setToolTip(card["label"])
                button.clicked.connect(
                    lambda checked, index=i: self.select_gpu(index)
                )
                self.gpu_buttons.append(button)
                self.gpu_cards_layout.addWidget(button)
            self.update_gpu_cards()
        else:
            missing = QLabel("Видеокарты не обнаружены")
            missing.setObjectName("muted")
            self.gpu_cards_layout.addWidget(missing)
        layout.addLayout(self.gpu_cards_layout)

        layout.addWidget(self.section_label("02  /  ПРИЛОЖЕНИЕ"))
        self.app_selector = QComboBox()
        self.app_selector.addItem("— Выбрать установленное приложение —", None)
        self.app_selector.currentIndexChanged.connect(self.select_app)
        layout.addWidget(self.app_selector)

        app_actions = QHBoxLayout()
        add_app = QPushButton("＋  ДОБАВИТЬ ПРИЛОЖЕНИЕ")
        add_app.clicked.connect(self.add_custom_app)
        app_actions.addWidget(add_app)

        self.refresh_button = QPushButton("↻")
        self.refresh_button.setFixedWidth(48)
        self.refresh_button.setToolTip("Обновить список приложений")
        self.refresh_button.clicked.connect(self.refresh_apps)
        app_actions.addWidget(self.refresh_button)
        layout.addLayout(app_actions)

        self.refresh_timer = QTimer(self)
        self.refresh_timer.timeout.connect(self.refresh_apps)
        self.refresh_timer.start(300000)
        self.refresh_apps()

        layout.addWidget(self.section_label("03  /  КОМАНДА ЗАПУСКА"))
        self.app_input = QLineEdit()
        self.app_input.setPlaceholderText("Например: glxgears или /путь/к/программе")
        layout.addWidget(self.app_input)

        browse = QPushButton("⌕  ВЫБРАТЬ ФАЙЛ")
        browse.clicked.connect(self.browse_file)
        layout.addWidget(browse)

        launch = QPushButton("▶   ПРОВЕРИТЬ GPU И ЗАПУСТИТЬ")
        launch.setObjectName("launchButton")
        launch.setMinimumHeight(62)
        launch.clicked.connect(self.launch_app)
        layout.addWidget(launch)

        self.status = QLabel("●  СИСТЕМА ГОТОВА К РАБОТЕ")
        self.status.setObjectName("statusPanel")
        self.status.setWordWrap(True)
        self.status.setMinimumHeight(48)
        layout.addWidget(self.status)

        footer = QLabel("GPU-CPU SWITCHER  •  CYBERPUNK EDITION")
        footer.setObjectName("muted")
        footer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(footer)

        self.apply_theme()

    def section_label(self, text):
        label = QLabel(text)
        label.setObjectName("sectionTitle")
        return label

    def select_gpu(self, index):
        self.gpus.setCurrentIndex(index)
        self.update_gpu_cards()

    def update_gpu_cards(self):
        selected = self.gpus.currentIndex()
        for i, button in enumerate(self.gpu_buttons):
            button.setChecked(i == selected)

    def refresh_apps(self):
        current = self.app_selector.currentData()
        self.app_selector.blockSignals(True)
        self.app_selector.clear()
        self.app_selector.addItem("— Выбрать приложение —", None)

        apps = {}
        for name, command, path in scan_apps():
            apps[name] = (command, path)

        try:
            custom_apps = json.loads(
                self.settings.value("custom_apps", "[]")
            )
        except (TypeError, ValueError):
            custom_apps = []

        for app in custom_apps:
            if isinstance(app, dict) and app.get("name") and app.get("command"):
                apps[app["name"]] = (app["command"], None)

        for name, (command, path) in sorted(
            apps.items(), key=lambda item: item[0].lower()
        ):
            self.app_selector.addItem(name, command)
            index = self.app_selector.count() - 1
            self.app_selector.setItemData(
                index, path, Qt.ItemDataRole.UserRole + 1
            )

        index = self.app_selector.findData(current)
        if index >= 0:
            self.app_selector.setCurrentIndex(index)

        self.app_selector.blockSignals(False)

    def add_custom_app(self):
        path, _ = QFileDialog.getOpenFileName(self, "Выбрать исполняемый файл")
        if not path:
            return
        name, ok = QInputDialog.getText(
            self, "Добавить приложение", "Название приложения:",
            text=os.path.basename(path)
        )
        if not ok or not name.strip():
            return
        try:
            custom_apps = json.loads(self.settings.value("custom_apps", "[]"))
        except (TypeError, ValueError):
            custom_apps = []
        custom_apps = [a for a in custom_apps if a.get("name") != name.strip()]
        custom_apps.append({"name": name.strip(), "command": shlex.quote(path)})
        self.settings.setValue("custom_apps", json.dumps(custom_apps, ensure_ascii=False))
        self.refresh_apps()
        index = self.app_selector.findData(shlex.quote(path))
        if index >= 0:
            self.app_selector.setCurrentIndex(index)

    def select_app(self, index):
        command = self.app_selector.itemData(index)
        if command:
            self.app_input.setText(command)

    def apply_theme(self):
        theme = self.settings.value("theme", "cyberpunk")

        if theme == "neon":
            colors = {
                "bg": "#080d18", "panel": "#101c2c",
                "accent": "#00f5ff", "accent2": "#ff35c8",
                "border": "#087f91", "text": "#e8fbff",
                "muted": "#70aab8", "button": "#123b50",
                "selected": "#12485b", "launch": "#087f91",
                "hover": "#17647a", "status": "#62ffd0"
            }
        else:
            colors = {
                "bg": "#0d0716", "panel": "#1b1028",
                "accent": "#ff55dc", "accent2": "#ff3bd4",
                "border": "#713b91", "text": "#f4eaff",
                "muted": "#9b83b2", "button": "#29133b",
                "selected": "#32113d", "launch": "#8c1bb0",
                "hover": "#49205f", "status": "#72ffd1"
            }

        c = colors
        QApplication.instance().setStyleSheet(f"""
            QWidget {{
                background-color: {c['bg']};
                color: {c['text']};
                font-family: "DejaVu Sans", sans-serif;
                font-size: 10pt;
            }}
            QDialog {{ background-color: {c['bg']}; }}
            QLabel {{ background: transparent; color: {c['text']}; }}
            QLabel#brandGPU {{
                color: {c['accent']}; font-size: 25pt; font-weight: 900;
            }}
            QLabel#brandSwitcher {{
                color: {c['text']}; font-size: 25pt; font-weight: 900;
            }}
            QLabel#muted {{
                color: {c['muted']}; font-size: 8pt; letter-spacing: 2px;
            }}
            QLabel#sectionTitle {{
                color: {c['accent']}; font-size: 9pt; font-weight: bold;
                padding-top: 8px; padding-bottom: 3px;
            }}
            QLabel#statusPanel {{
                background: {c['panel']}; color: {c['status']};
                border: 1px solid {c['border']}; border-radius: 9px;
                padding: 12px; font-weight: bold;
            }}
            QComboBox, QLineEdit {{
                background: {c['panel']}; color: {c['text']};
                border: 1px solid {c['border']}; border-radius: 9px;
                padding: 12px;
            }}
            QComboBox:hover, QLineEdit:focus {{
                border: 1px solid {c['accent']};
            }}
            QComboBox QAbstractItemView {{
                background: {c['panel']}; color: {c['text']};
                selection-background-color: {c['selected']};
                border: 1px solid {c['accent']};
            }}
            QPushButton {{
                background: {c['button']}; color: {c['text']};
                border: 1px solid {c['border']}; border-radius: 9px;
                padding: 11px; font-weight: bold;
            }}
            QPushButton:hover {{
                background: {c['hover']}; border: 1px solid {c['accent']};
            }}
            QPushButton#gearButton {{
                color: {c['accent']}; font-size: 19pt;
                border: 1px solid {c['accent']};
            }}
            QPushButton#gpuCard {{
                background: {c['panel']}; border: 1px solid {c['border']};
                border-radius: 12px; padding: 14px;
                text-align: left;
            }}
            QPushButton#gpuCard:checked {{
                background: {c['selected']};
                border: 2px solid {c['accent']};
                color: white;
            }}
            QPushButton#launchButton {{
                background: {c['launch']}; color: white;
                border: 2px solid {c['accent']}; border-radius: 12px;
                font-size: 12pt; font-weight: 900;
            }}
            QPushButton#launchButton:hover {{ background: {c['hover']}; }}
            QCheckBox {{ spacing: 10px; background: transparent; }}
            QCheckBox::indicator {{
                width: 18px; height: 18px;
                border: 1px solid {c['accent']}; border-radius: 4px;
                background: {c['panel']};
            }}
            QCheckBox::indicator:checked {{ background: {c['accent']}; }}
            QMessageBox {{ background: {c['bg']}; }}
            QMessageBox QLabel {{ color: {c['text']}; }}
        """)

    def open_settings(self):
        dialog = SettingsDialog(self)
        dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
        dialog.exec()


    def get_gpu_profiles(self):
        try:
            profiles = json.loads(
                self.settings.value("gpu_profiles", "[]")
            )
            return profiles if isinstance(profiles, list) else []
        except (TypeError, ValueError):
            return []

    def create_gpu_profile(self, name, command, desktop_path=None):
        args = shlex.split(command)
        if not args:
            raise RuntimeError("Пустая команда запуска.")

        env = os.environ.copy()
        env["DRI_PRIME"] = "1"
        renderer, error = get_renderer(env)

        if not renderer_matches("NVIDIA", renderer or ""):
            raise RuntimeError(
                "NVIDIA не прошла проверку: "
                + str(renderer or error)
            )

        profiles = self.get_gpu_profiles()
        for old in profiles[:]:
            if old.get("name") == name:
                self.remove_gpu_profile(old["id"])
                profiles = self.get_gpu_profiles()

        profile_id = hashlib.sha256(
            (name + "\0" + command + "\0" + str(desktop_path or "")).encode("utf-8")
        ).hexdigest()[:16]

        applications = os.path.expanduser(
            "~/.local/share/applications"
        )
        scripts = os.path.expanduser(
            "~/.local/bin/gpu-cpu-switcher-profiles"
        )
        os.makedirs(applications, exist_ok=True)
        os.makedirs(scripts, exist_ok=True)

        wrapper = os.path.join(scripts, profile_id + ".sh")
        with open(wrapper, "w", encoding="utf-8") as f:
            f.write(
                "#!/bin/sh\n"
                "export DRI_PRIME=1\n"
                "exec " + shlex.join(args) + "\n"
            )
        os.chmod(wrapper, 0o755)

        launcher_mode = None
        launcher_target = None
        launcher_original = None

        if desktop_path:
            source = os.path.abspath(os.path.expanduser(desktop_path))
            if not os.path.isfile(source):
                raise RuntimeError(
                    "Исходный ярлык не найден: " + source
                )

            with open(source, "r", encoding="utf-8") as f:
                original = f.read()

            user_apps = os.path.realpath(applications)
            source_real = os.path.realpath(source)

            try:
                is_user_launcher = (
                    os.path.commonpath([user_apps, source_real]) == user_apps
                )
            except ValueError:
                is_user_launcher = False

            if is_user_launcher:
                launcher_mode = "in_place"
                launcher_target = source
                launcher_original = original
            else:
                launcher_mode = "override"
                launcher_target = os.path.join(
                    applications, os.path.basename(source)
                )
                if os.path.exists(launcher_target):
                    raise RuntimeError(
                        "В пользовательской папке уже есть ярлык с таким "
                        "именем. Сначала проверь его: " + launcher_target
                    )

            lines = original.splitlines(keepends=True)
            in_entry = False
            replaced = False
            output = []

            escaped_wrapper = (
                wrapper.replace("\\", "\\\\").replace('"', '\\"')
            )

            for line in lines:
                stripped = line.strip()
                if stripped.startswith("[") and stripped.endswith("]"):
                    in_entry = stripped == "[Desktop Entry]"

                if in_entry and re.match(r"^\s*Exec\s*=", line):
                    newline = "\r\n" if line.endswith("\r\n") else "\n"
                    output.append('Exec="' + escaped_wrapper + '"' + newline)
                    replaced = True
                else:
                    output.append(line)

            if not replaced:
                raise RuntimeError(
                    "В исходном ярлыке не найдена команда Exec."
                )

            with open(launcher_target, "w", encoding="utf-8") as f:
                f.write("".join(output))

        profiles.append({
            "id": profile_id,
            "name": name,
            "command": command,
            "launcher_mode": launcher_mode,
            "launcher_target": launcher_target,
            "launcher_original": launcher_original
        })

        self.settings.setValue(
            "gpu_profiles",
            json.dumps(profiles, ensure_ascii=False)
        )
        self.settings.sync()

        try:
            subprocess.run(
                ["update-desktop-database", applications],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5
            )
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass

    def remove_gpu_profile(self, profile_id):
        profiles = self.get_gpu_profiles()
        profile = next(
            (x for x in profiles if x.get("id") == profile_id),
            None
        )
        if not profile:
            return

        mode = profile.get("launcher_mode")
        target = profile.get("launcher_target")

        if mode == "in_place" and target:
            original = profile.get("launcher_original")
            if original is not None:
                with open(target, "w", encoding="utf-8") as f:
                    f.write(original)

        elif mode == "override" and target:
            if os.path.isfile(target):
                os.remove(target)

        applications = os.path.expanduser(
            "~/.local/share/applications"
        )
        scripts = os.path.expanduser(
            "~/.local/bin/gpu-cpu-switcher-profiles"
        )

        # Удаляем также ярлыки старого формата.
        for path in (
            os.path.join(
                applications,
                "gpu-cpu-switcher-" + profile_id + ".desktop"
            ),
            os.path.join(scripts, profile_id + ".sh")
        ):
            if os.path.isfile(path):
                os.remove(path)

        profiles = [
            x for x in profiles if x.get("id") != profile_id
        ]
        self.settings.setValue(
            "gpu_profiles",
            json.dumps(profiles, ensure_ascii=False)
        )
        self.settings.sync()

        try:
            subprocess.run(
                ["update-desktop-database", applications],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5
            )
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass

    def show_gpu_toast(self, card):
        toast = QWidget()
        toast.setWindowFlags(
            Qt.WindowType.Tool |
            Qt.WindowType.FramelessWindowHint |
            Qt.WindowType.WindowStaysOnTopHint
        )
        toast.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

        layout = QVBoxLayout(toast)
        label = QLabel(f"GPU ACTIVE\\n{card['label']}")
        label.setWordWrap(True)
        layout.addWidget(label)

        toast.setStyleSheet("""
            QWidget {
                background-color: #202b40;
                color: #8cf2b8;
                border: 1px solid #38bdf8;
                border-radius: 12px;
                padding: 10px;
                font-weight: bold;
            }
        """)

        toast.adjustSize()
        screen = QGuiApplication.primaryScreen()
        if screen:
            area = screen.availableGeometry()
            toast.move(area.right() - toast.width() - 20, area.top() + 20)

        self.gpu_toast = toast
        toast.show()
        QTimer.singleShot(5000, toast.close)

    def browse_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Выбрать приложение"
        )
        if path:
            self.app_input.setText(path)

    def launch_app(self):
        command = self.app_input.text().strip()
        card = self.gpus.currentData()

        if not command:
            self.status.setText("Укажи приложение!")
            return

        if not card:
            self.status.setText("Видеокарты не обнаружены.")
            return

        try:
            args = shlex.split(command)
            env = os.environ.copy()
            env.pop("DRI_PRIME", None)

            vendor = card["vendor"]
            renderer = None

            if vendor == "Intel":
                renderer, error = get_renderer(env)

                if not renderer_matches("Intel", renderer or ""):
                    raise RuntimeError(
                        f"Выбрана Intel, но проверка показала: "
                        f"{renderer or error}"
                    )

            elif vendor == "NVIDIA":
                attempts = ["1", card["pci"]]

                for method in attempts:
                    test_env = env.copy()
                    test_env["DRI_PRIME"] = method

                    renderer, error = get_renderer(test_env)

                    if renderer_matches("NVIDIA", renderer or ""):
                        env = test_env
                        break
                else:
                    raise RuntimeError(
                        f"NVIDIA не прошла проверку. "
                        f"Обнаружено: {renderer or error}. "
                        "Запуск отменён, чтобы не использовать Intel."
                    )

            else:
                raise RuntimeError(
                    "Проверка пока поддерживает Intel и NVIDIA."
                )

            self.status.setText(
                f"Проверка пройдена: {renderer}. Запускаю!"
            )
            if self.settings.value("show_fps", False, type=bool):
                import shutil
                if not shutil.which("mangohud"):
                    raise RuntimeError("MangoHud не установлен: sudo apt install mangohud")
                args = ["mangohud", "--dlsym"] + args

            subprocess.Popen(args, env=env)
            self.show_gpu_toast(card)

        except Exception as e:
            self.status.setText(f"Ошибка: {e}")
            show_notice("ОШИБКА!!!!", "#dc2626", str(e))


app = QApplication(sys.argv)

window = GPUSwitcher()
window.show()
sys.exit(app.exec())
