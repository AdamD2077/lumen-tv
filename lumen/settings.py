"""Settings, the file browser and per-app menus, all built from list pages."""

import os
import re
import subprocess
from pathlib import Path

from . import __version__, config
from . import apps as catalog
from . import i18n
from .i18n import tr
from .widgets import Item, ListPage, PromptPage


def run(*cmd, timeout=30):
    """Run a command, returning (ok, stdout). Missing tools just count as failure."""
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode == 0, p.stdout
    except (OSError, subprocess.SubprocessError):
        return False, ""


def split_terse(line):
    """Split one line of `nmcli -t` output, where literal colons are escaped."""
    return [part.replace("\\:", ":").replace("\\\\", "\\")
            for part in re.split(r"(?<!\\):", line)]


# --- root ---------------------------------------------------------------

def root_items(shell):
    def page(title, builder, glyph, subtitle=""):
        return lambda: shell.push(ListPage(shell, title, builder, subtitle, glyph))

    def build(_page):
        return [
            Item(tr("Network"), tr("Wi-Fi and connection status"), "wifi",
                 action=page(tr("Network"), lambda p: wifi_items(shell, p), "wifi")),
            Item(tr("Controllers & Bluetooth"), tr("Pair a gamepad, remote or speaker"), "bluetooth",
                 action=page(tr("Bluetooth"), lambda p: bluetooth_items(shell, p), "bluetooth",
                             tr("Put the controller in pairing mode, then scan."))),
            Item(tr("Sound"), tr("Output and volume"), "volume",
                 action=page(tr("Sound"), lambda p: sound_items(shell, p), "volume")),
            Item(tr("Display"), tr("Resolution"), "display",
                 action=page(tr("Display"), lambda p: display_items(shell, p), "display")),
            Item(tr("Android"), tr("Apps, APK install, memory"), "android",
                 action=lambda: shell.push(android_page(shell))),
            Item(tr("Web apps"), tr("Add sites to the home screen"), "globe",
                 action=page(tr("Web apps"), lambda p: webapp_items(shell, p), "globe")),
            Item(tr("Remote access"), tr("Control and manage this TV from a phone or computer"),
                 "display", tr("On") if shell.cfg["remote_access"] else tr("Off"),
                 action=page(tr("Remote access"), lambda p: remote_items(shell, p), "display",
                             tr("Open the address in a web browser on the same network, "
                             "then enter the PIN."))),
            Item(tr("System update"), tr("Get the latest version of Lumen TV"), "refresh",
                 action=page(tr("System update"), lambda p: update_items(shell, p), "refresh",
                             tr("Updates are downloaded from the Lumen TV project page."))),
            Item(tr("Language"), tr("The language of Lumen TV's own screens"), "globe",
                 i18n.LANGUAGES.get(shell.cfg["language"], ""),
                 action=page(tr("Language"), lambda p: language_items(shell), "globe")),
            Item(tr("About"), f"Lumen TV {__version__}", "info",
                 action=page(tr("About"), lambda p: about_items(shell), "info")),
            Item(tr("Power"), tr("Restart or shut down"), "power",
                 action=page(tr("Power"), lambda p: power_items(shell), "power")),
        ]
    return build


def language_items(shell):
    def choose(code):
        if code == shell.cfg["language"]:
            return shell.pop()
        shell.cfg["language"] = code
        config.save(shell.cfg)
        i18n.use(code)
        # Every screen is built with its text in it: start afresh.
        shell.toast(tr("Restarting Lumen TV…"))
        shell.restart_soon()

    return [Item(name, icon="check" if code == shell.cfg["language"] else "globe",
                 action=lambda c=code: choose(c)) for code, name in i18n.LANGUAGES.items()]


# --- network ------------------------------------------------------------

def network_summary():
    ok, out = run("nmcli", "-t", "-f", "TYPE,STATE,CONNECTION", "device", timeout=5)
    if not ok:
        return ""
    for line in out.splitlines():
        kind, state, name = (split_terse(line) + ["", "", ""])[:3]
        if state == "connected" and kind in ("wifi", "ethernet"):
            return tr("Wired") if kind == "ethernet" else name
    return tr("Offline")


def parse_wifi(out):
    """nmcli wifi list -> [{ssid, signal, secure, active}], strongest first, no duplicates."""
    best = {}
    for line in out.splitlines():
        parts = split_terse(line)
        if len(parts) < 4 or not parts[1]:
            continue
        net = {"active": parts[0] == "*", "ssid": parts[1],
               "signal": int(parts[2] or 0), "secure": parts[3] not in ("", "--")}
        old = best.get(net["ssid"])
        if not old or net["active"] or (net["signal"] > old["signal"] and not old["active"]):
            best[net["ssid"]] = net
    return sorted(best.values(), key=lambda n: (not n["active"], -n["signal"]))


def wifi_items(shell, page):
    def load():
        _, out = run("nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "device", "wifi", "list")
        _, saved = run("nmcli", "-t", "-f", "NAME", "connection", "show")
        return parse_wifi(out), {split_terse(s)[0] for s in saved.splitlines()}

    def connect(net, password=None):
        cmd = ["nmcli", "device", "wifi", "connect", net["ssid"]]
        if password:
            cmd += ["password", password]

        def done(result):
            shell.toast(tr("Connected to {name}", name=net['ssid']) if result[0]
                        else tr("Could not connect to {name}", name=net['ssid']))
            shell.update_network()
            page.refresh()

        shell.busy(tr("Connecting to {name}…", name=net['ssid']), lambda: run(*cmd, timeout=45), done)

    def choose(net, saved):
        if net["active"]:
            return
        if net["secure"] and net["ssid"] not in saved:
            shell.push(PromptPage(shell, net["ssid"], lambda pw: connect(net, pw),
                                  subtitle=tr("Enter the Wi-Fi password"), glyph="wifi"))
        else:
            connect(net)

    def show(result):
        if isinstance(result, Exception):
            return page.set_items([Item(tr("Could not read Wi-Fi networks"))])
        nets, saved = result
        items = [Item(tr("Scan again"), icon="refresh", action=page.refresh)]
        for net in nets:
            detail = (tr("Secured · signal {percent}%", percent=net["signal"]) if net["secure"]
                      else tr("Open · signal {percent}%", percent=net["signal"]))
            items.append(Item(net["ssid"], detail, "wifi",
                              tr("Connected") if net["active"] else "",
                              action=lambda n=net: choose(n, saved)))
        if not nets:
            items.append(Item(tr("No Wi-Fi networks found")))
        page.set_items(items)

    page.loading(tr("Looking for networks…"))
    from .widgets import run_async
    run_async(load, show)


# --- bluetooth ----------------------------------------------------------

def bluetooth_items(shell, page):
    def load():
        _, out = run("bluetoothctl", "devices")
        devices = []
        for line in out.splitlines():
            m = re.match(r"Device ([0-9A-F:]{17}) (.+)", line)
            if not m or m.group(2).replace("-", ":") == m.group(1):
                continue    # unnamed devices only show their address; skip the noise
            _, info = run("bluetoothctl", "info", m.group(1))
            devices.append({"mac": m.group(1), "name": m.group(2),
                            "paired": "Paired: yes" in info,
                            "connected": "Connected: yes" in info})
        return sorted(devices, key=lambda d: (not d["connected"], not d["paired"], d["name"]))

    def scan():
        run("bluetoothctl", "power", "on")
        shell.busy(tr("Scanning for devices…"),
                   lambda: run("bluetoothctl", "--timeout", "10", "scan", "on", timeout=20),
                   lambda _r: page.refresh())

    def toggle(dev):
        mac = dev["mac"]

        def work():
            if dev["connected"]:
                return run("bluetoothctl", "disconnect", mac)[0]
            if not dev["paired"]:
                run("bluetoothctl", "pair", mac, timeout=40)
            run("bluetoothctl", "trust", mac)
            return run("bluetoothctl", "connect", mac, timeout=40)[0]

        def done(ok):
            done_text = (tr("Disconnected: {name}", name=dev["name"]) if dev["connected"]
                         else tr("Connected: {name}", name=dev["name"]))
            shell.toast(done_text if ok is True
                        else tr("Could not connect to {name}", name=dev['name']))
            page.refresh()

        shell.busy(tr("Disconnecting {name}…", name=dev["name"]) if dev["connected"]
                   else tr("Connecting to {name}…", name=dev["name"]),
                   work, done)

    def show(devices):
        items = [Item(tr("Scan for devices"), tr("Takes about ten seconds"), "refresh", action=scan)]
        if isinstance(devices, list):
            for dev in devices:
                state = tr("Connected") if dev["connected"] else tr("Paired") if dev["paired"] else ""
                items.append(Item(dev["name"], dev["mac"], "bluetooth", state,
                                  action=lambda d=dev: toggle(d)))
        page.set_items(items)

    page.loading()
    from .widgets import run_async
    run_async(load, show)


# --- sound / display / power / about -------------------------------------

def sound_items(shell, page):
    from . import audio
    percent, muted = audio.volume()
    level = tr("No sound device") if percent is None else tr("Muted") if muted else f"{percent}%"
    outputs = audio.outputs()
    current = next((o["name"] for o in outputs if o["current"]), tr("None found"))

    def do(action, *args):
        action(*args)
        page.refresh()

    def choose_output():
        def build(sub_page):
            def pick(output):
                if audio.set_output(output["id"]):
                    shell.toast(tr("Sound now plays through {name}", name=output['name']))
                else:
                    shell.toast(tr("Could not switch the sound output"))
                shell.pop()

            found = audio.outputs()
            return [Item(o["name"], icon="volume", value=tr("Selected") if o["current"] else "",
                         action=lambda o=o: pick(o)) for o in found] or [
                Item(tr("No sound outputs found"), tr("Check that the TV or speaker is connected"))]

        shell.push(ListPage(shell, tr("Sound output"), build, glyph="volume",
                            subtitle=tr("Where sound plays: the TV over HDMI, the headphone "
                                     "jack, or a Bluetooth speaker that is connected.")))

    return [
        Item(tr("Output"), tr("Where sound plays"), "volume", current, action=choose_output),
        Item(tr("Volume up"), icon="volume", value=level,
             action=lambda: do(audio.change_volume, 1)),
        Item(tr("Volume down"), icon="volume", action=lambda: do(audio.change_volume, -1)),
        Item(tr("Mute"), icon="volume", action=lambda: do(audio.toggle_mute)),
    ]


def display_items(shell, page):
    from . import sway as sw
    cfg = shell.cfg
    outputs = [o for o in shell.sway.outputs() if o.get("active") and o.get("current_mode")]

    def describe(setting):
        if setting == "auto":
            return tr("Automatic")
        if setting == "native":
            return tr("Highest")
        for out in outputs:
            for mode in out.get("modes", []):
                if sw.mode_key(mode) == setting:
                    return sw.mode_label(mode)
        return tr("Automatic")

    def choose(setting):
        previous = cfg["display_mode"]
        if setting == previous:
            return shell.pop()
        cfg["display_mode"] = setting
        shell.sway.setup_outputs(setting)
        shell.pop()
        confirm_display(shell, previous)

    def resolutions():
        def build(_p):
            current = cfg["display_mode"]
            mark = lambda s: tr("Selected") if s == current else ""
            items = [
                Item(tr("Automatic"), tr("Up to 1080p. Smoothest on a Raspberry Pi"), "display",
                     mark("auto"), action=lambda: choose("auto")),
                Item(tr("Highest"), tr("The largest resolution the TV offers"), "display",
                     mark("native"), action=lambda: choose("native")),
            ]
            seen = set()
            for out in outputs:
                for mode in sw.available_modes(out):
                    key = sw.mode_key(mode)
                    if key not in seen:
                        seen.add(key)
                        items.append(Item(sw.mode_label(mode), value=mark(key),
                                          action=lambda k=key: choose(k)))
            return items
        shell.push(ListPage(shell, tr("Resolution"), build, glyph="display",
                            subtitle=tr("Higher resolutions are sharper but make the "
                                     "interface and video work harder.")))

    def toggle_animations():
        cfg["animations"] = not cfg["animations"]
        config.save(cfg)
        shell.apply_animations()
        page.refresh()

    items = [
        Item(tr("Resolution"), tr("Screen resolution and refresh rate"), "display",
             describe(cfg["display_mode"]), action=resolutions),
        Item(tr("Animations"), tr("Turn off if moving around feels slow"), "refresh",
             tr("On") if cfg["animations"] else tr("Off"), action=toggle_animations),
    ]
    for out in outputs:
        mode = out["current_mode"]
        items.append(Item(out["name"], f"{out.get('make', '')} {out.get('model', '')}".strip(),
                          value=tr("Now: {mode}", mode=sw.mode_label(mode))))
    return items


def confirm_display(shell, previous, seconds=15):
    """Keep the new resolution only if the user can see the screen to say so."""
    from gi.repository import GLib
    state = {"timer": 0, "decided": False}

    def finish(keep):
        if state["decided"]:
            return
        state["decided"] = True
        if state["timer"]:
            GLib.source_remove(state["timer"])
        if keep:
            config.save(shell.cfg)
        else:
            shell.cfg["display_mode"] = previous
            shell.sway.setup_outputs(previous)
        if shell.page is page:
            shell.pop()

    def timeout():
        state["timer"] = 0
        if not state["decided"]:
            state["decided"] = True
            shell.cfg["display_mode"] = previous
            shell.sway.setup_outputs(previous)
            if shell.page is page:
                shell.pop()
            shell.toast(tr("Resolution restored"))
        return False

    page = ListPage(shell, tr("Keep this resolution?"), lambda _p: [
        Item(tr("Keep"), icon="check", action=lambda: finish(True)),
        Item(tr("Go back"), tr("Return to the previous resolution"), "close",
             action=lambda: finish(False)),
    ], subtitle=tr("If you do nothing, the previous resolution returns in {seconds} seconds.", seconds=seconds),
        glyph="display")
    page.on_close = lambda: finish(False)        # Back means "go back"
    state["timer"] = GLib.timeout_add_seconds(seconds, timeout)
    shell.push(page)


def exit_to_console(shell):
    # Tells lumen-session to give a shell instead of starting over.
    try:
        Path(os.environ.get("XDG_RUNTIME_DIR") or "/tmp", "lumen-exit").touch()
    except OSError:
        pass
    shell.sway.command("exit")


def power_items(shell):
    return [
        Item(tr("Restart"), icon="refresh", action=lambda: run("systemctl", "reboot")),
        Item(tr("Shut down"), icon="power", action=lambda: run("systemctl", "poweroff")),
        Item(tr("Exit to console"), tr("Leave Lumen TV; type exit to come back"), "close",
             action=lambda: exit_to_console(shell)),
    ]


def about_items(shell=None):
    def read(path):
        try:
            return Path(path).read_text(errors="replace").strip("\x00\n ")
        except OSError:
            return ""

    mem = re.search(r"MemTotal:\s+(\d+)", read("/proc/meminfo"))
    _, ips = run("hostname", "-I", timeout=5)
    os_name = re.search(r'PRETTY_NAME="(.*)"', read("/etc/os-release"))
    return [
        Item("Lumen TV", value=__version__),
        Item(tr("Device"), value=read("/proc/device-tree/model") or tr("Unknown")),
        Item(tr("Memory"), value=f"{int(mem.group(1)) / 1048576:.1f} GB" if mem else tr("Unknown")),
        Item(tr("System"), value=os_name.group(1) if os_name else tr("Unknown")),
        Item(tr("Graphics"), value=shell.graphics() if shell else tr("Unknown")),
        Item(tr("IP address"), value=ips.split()[0] if ips.split() else tr("Not connected")),
    ]


# --- remote access ------------------------------------------------------

def remote_items(shell, page):
    from . import remote
    enabled = shell.cfg["remote_access"]

    def toggle():
        shell.cfg["remote_access"] = not enabled
        config.save(shell.cfg)
        page.refresh()

    items = [Item(tr("Remote access"), tr("Anyone on your network who knows the PIN can control "
                  "this TV"), "display", tr("On") if enabled else tr("Off"), action=toggle)]
    if enabled:
        auth = remote.Auth()
        _, ips = run("hostname", "-I", timeout=5)
        port = shell.cfg.get("remote_port") or remote.DEFAULT_PORT
        address = f"http://{ips.split()[0]}:{port}" if ips.split() else tr("Not connected")

        def new_pin():
            auth.new_pin()
            shell.toast(tr("New PIN set. Paired devices must pair again."))
            page.refresh()

        items += [
            Item(tr("Address"), tr("Type this into a browser on your phone or computer"),
                 "globe", address),
            Item(tr("PIN"), icon="check", value=" ".join(auth.pin)),
            Item(tr("Change PIN"), tr("Also signs out every paired device"), "refresh",
                 action=new_pin),
        ]
    return items


# --- system update ------------------------------------------------------

def parse_update_check(output):
    """`lumen-update check` output -> (installed, latest) commit ids."""
    values = dict(line.split("=", 1) for line in output.splitlines() if "=" in line)
    return values.get("installed", "unknown"), values.get("latest", "")


def update_status():
    """Ask the update server. Returns (installed, latest, error message)."""
    try:
        p = subprocess.run([str(config.ROOT / "bin/lumen-update"), "check"],
                           capture_output=True, text=True, timeout=40)
    except (OSError, subprocess.SubprocessError):
        return "unknown", "", "Could not check for updates"
    installed, latest = parse_update_check(p.stdout)
    error = "" if p.returncode == 0 and latest else (
        p.stderr.strip().splitlines() or ["Could not check for updates"])[-1]
    return installed, latest, error


def update_available(installed, latest):
    return bool(latest) and installed != latest


def update_items(shell, page):
    def apply():
        def work():
            try:
                return subprocess.run(
                    ["sudo", "-n", str(config.ROOT / "bin/lumen-update"), "apply"],
                    capture_output=True, text=True, timeout=1800)
            except (OSError, subprocess.SubprocessError) as e:
                return e

        def done(result):
            if getattr(result, "returncode", 1) == 0:
                shell.toast(tr("Update installed. Restarting Lumen TV…"))
                shell.restart_soon()
            else:
                lines = (getattr(result, "stderr", "") or "").strip().splitlines()
                shell.toast(tr(lines[-1]) if lines else tr("The update could not be installed"))
                page.refresh()

        shell.busy(tr("Updating Lumen TV…"), work, done,
                   hint=tr("This can take a few minutes. Please keep the device powered on."))

    def system():
        def work():
            return run("sudo", "-n", str(config.ROOT / "bin/lumen-update"), "system",
                       timeout=3600)[0]

        def done(ok):
            if ok is not True:
                shell.toast(tr("The system updates could not be installed"))
            elif os.path.exists("/run/reboot-required"):
                shell.toast(tr("System updated. Restart to finish."))
            else:
                shell.toast(tr("System packages are up to date"))

        shell.busy(tr("Updating the system…"), work, done,
                   hint=tr("This can take a long time. Please keep the device powered on."))

    def rollback():
        def work():
            return run("sudo", "-n", str(config.ROOT / "bin/lumen-update"), "rollback",
                       timeout=60)[0]

        def done(ok):       # on success the launcher has been restarted by now
            if ok is not True:
                shell.toast(tr("The previous version could not be restored"))

        shell.busy(tr("Going back to the previous version…"), work, done)

    def confirm_rollback():
        shell.push(ListPage(shell, tr("Previous version"), lambda _p: [
            Item(tr("Cancel"), icon="close", action=shell.pop),
            Item(tr("Go back to the previous version"), icon="refresh", action=rollback),
        ], subtitle=tr("Undoes the last Lumen TV update. Your settings and apps are kept."),
            glyph="refresh"))

    def show(status):
        if isinstance(status, Exception):
            status = ("unknown", "", "Could not check for updates")
        installed, latest, error = status
        current = Item(tr("Installed version"), value=f"{__version__} ({installed[:7]})")
        check = Item(tr("Check again"), icon="refresh", action=page.refresh)
        if error:
            items = [Item(tr(error), tr("Check the network connection and try again"), "close"),
                     check, current]
        elif update_available(installed, latest):
            items = [Item(tr("Update now"), tr("A new version is available ({latest})", latest=latest[:7]),
                          "check", action=apply), check, current]
        else:
            items = [Item(tr("Lumen TV is up to date"), icon="check"), check, current]
        items.append(Item(tr("Update system packages"), tr("The browser and the system itself. "
                          "Also happens daily by itself"), "refresh",
                          action=system))
        if os.path.isdir(f"{config.ROOT}.old"):
            items.append(Item(tr("Previous version"), tr("Undo the last Lumen TV update"),
                              "close", action=confirm_rollback))
        shell.set_update_ready(not error and update_available(installed, latest))
        page.set_items(items)

    page.loading(tr("Checking for updates…"))
    from .widgets import run_async
    run_async(update_status, show)


# --- web apps -----------------------------------------------------------

def webapp_items(shell, page):
    def add():
        def with_name(name):
            def with_url(url):
                if not catalog.is_web_url(catalog.normalize_url(url)):
                    # Ask again rather than adding a tile that cannot open.
                    shell.toast(tr("That is not a web address"))
                    return ask_url(url)
                catalog.add_web_app(shell.cfg, name, url)
                shell.save()
                shell.toast(tr("{name} added to the home screen", name=name))

            def ask_url(text):
                shell.push(PromptPage(shell, tr("Address"), with_url, glyph="globe",
                                      subtitle=tr("The web address of {name}", name=name),
                                      initial=text))
            ask_url("https://")
        shell.push(PromptPage(shell, tr("Name"), with_name, glyph="globe",
                              subtitle=tr("What should the app be called?")))

    def restore():
        have = {w["id"] for w in shell.cfg["web_apps"]}
        shell.cfg["web_apps"] += [w for w in config.DEFAULT_WEB_APPS if w["id"] not in have]
        shell.cfg["hidden"] = []
        shell.save()
        shell.toast(tr("Default apps restored"))

    return [
        Item(tr("Add a web app"), tr("Any site becomes a full-screen app"), "plus", action=add),
        Item(tr("Restore default and hidden apps"), icon="refresh", action=restore),
    ]


ZOOM_STEPS = [1, 1.25, 1.5, 1.75, 2]


def webapp_edit_page(shell, app_id):
    """Edit one web app. Every change is saved at once."""
    def entry():
        return next((w for w in shell.cfg["web_apps"] if w.get("id") == app_id), None)

    def change(page, **fields):
        if catalog.edit_web_app(shell.cfg, app_id, **fields):
            shell.save()
        else:
            shell.toast(tr("That is not a usable value"))
        page.refresh()

    def build(page):
        web = entry()
        if web is None:
            return [Item(tr("This web app no longer exists"))]
        zoom = web.get("zoom") or 1
        tv = bool(web.get("user_agent"))

        def next_zoom():
            later = [z for z in ZOOM_STEPS if z > zoom]
            change(page, zoom=later[0] if later else ZOOM_STEPS[0])

        return [
            Item(tr("Name"), icon="info", value=web.get("name", ""),
                 action=lambda: shell.push(PromptPage(
                     shell, tr("Name"), lambda text: change(page, name=text),
                     initial=web.get("name", ""), glyph="globe",
                     subtitle=tr("What the app is called on the home screen")))),
            Item(tr("Address"), icon="globe", value=web.get("url", ""),
                 action=lambda: shell.push(PromptPage(
                     shell, tr("Address"), lambda text: change(page, url=text),
                     initial=web.get("url", ""), glyph="globe",
                     subtitle=tr("The web address this app opens")))),
            Item(tr("TV interface"), tr("Ask the site for its TV version, where it has one "
                 "(YouTube does)"), "display", tr("On") if tv else tr("Off"),
                 action=lambda: change(page, tv=not tv)),
            Item(tr("Zoom"), tr("Make the site larger for viewing from the sofa"), "search",
                 f"{round(zoom * 100)}%", action=next_zoom),
        ]

    web = entry()
    return ListPage(shell, tr("Edit"), build, glyph="globe",
                    subtitle=tr("{name}. Changes apply the next time the app is opened.",
                                name=(web or {}).get("name", "")))


# --- android ------------------------------------------------------------

def find_files(roots, extensions, limit=200):
    found = []
    for root in roots:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            if dirpath[len(str(root)):].count(os.sep) >= 3:
                dirnames[:] = []
            found += [Path(dirpath) / f for f in filenames
                      if Path(f).suffix.lower() in extensions]
            if len(found) >= limit:
                return sorted(found)[:limit]
    return sorted(found)


def storage_roots():
    user = os.environ.get("USER", "")
    roots = [Path.home()]
    for base in (Path("/media") / user, Path("/run/media") / user):
        if base.is_dir():
            roots += sorted(p for p in base.iterdir() if p.is_dir())
    return roots


def android_page(shell):
    return ListPage(shell, tr("Android"), lambda p: android_items(shell, p), glyph="android",
                    subtitle=tr("Android apps run in a container (Waydroid) next to Lumen TV."))


def android_items(shell, page):
    state = catalog.android_state()
    if state == "missing":
        return [Item(tr("Android support is not installed"),
                     tr("Run the Lumen TV installer without --no-android"))]

    def helper(text, *args, hint="", then=None):
        def done(result):
            ok = getattr(result, "returncode", 1) == 0
            lines = (getattr(result, "stderr", "") or "").strip().splitlines()
            shell.toast(tr("Done") if ok else (tr(lines[-1]) if lines else tr("That did not work")))
            page.refresh()
            if ok and then:
                then()
        shell.busy(text, lambda: catalog.android_helper(*args), done, hint=hint)

    if state == "uninitialized":
        hint = tr("Downloads about 1 GB. Please keep the device powered on.")
        return [
            Item(tr("Set up Android"), tr("Download the Android system image"), "android",
                 action=lambda: helper(tr("Downloading Android…"), "setup", hint=hint)),
            Item(tr("Set up Android with Google apps"), tr("Includes the Play Store; "
                 "the device must be registered with Google before sign-in works"), "android",
                 action=lambda: helper(tr("Downloading Android…"), "setup", "--gapps", hint=hint)),
        ]

    def install_apk():
        def build(_p):
            apks = find_files(storage_roots(), {".apk"})
            if not apks:
                return [Item(tr("No APK files found"),
                             tr("Copy .apk files to a USB drive or the home folder"))]
            return [Item(a.name, str(a.parent), "file",
                         action=lambda a=a: helper(tr("Installing {name}…", name=a.name), "install", str(a),
                                                   then=shell.reload_apps))
                    for a in apks]
        shell.push(ListPage(shell, tr("Install APK"), build, glyph="android",
                            subtitle=tr("APK files on this device and on USB drives.")))

    def toggle_autostart():
        shell.cfg["android_autostart"] = not shell.cfg["android_autostart"]
        config.save(shell.cfg)
        page.refresh()

    return android_store_items(shell, page) + [
        Item(tr("Open Android home screen"), icon="android",
             action=lambda: shell.open_android()),
        Item(tr("Install an APK"), tr("From a USB drive or the home folder"), "plus",
             action=install_apk),
        Item(tr("Start Android at boot"), tr("Apps open instantly, at the cost of memory"),
             "refresh", tr("On") if shell.cfg["android_autostart"] else tr("Off"),
             action=toggle_autostart),
        Item(tr("Stop Android"), tr("Frees memory until the next Android app is opened"), "power",
             action=lambda: helper(tr("Stopping Android…"), "stop")),
    ]


# --- store --------------------------------------------------------------

def android_store_items(shell, page):
    """Rows that install an Android app store, for those not installed yet."""
    from . import store
    if catalog.android_state() != "ready":
        return []
    have = {a.package for a in shell.apps if a.kind == "android"}
    items = []
    for package, (name, about) in store.ANDROID_STORES.items():
        if package in have:
            continue

        def work(report, package=package):
            path = store.download_android_store(
                package, report=lambda fraction, _t=None: report(fraction, tr("Downloading")))
            report(None, tr("Installing in Android…"))
            try:
                return catalog.android_helper("install", str(path))
            finally:
                path.unlink(missing_ok=True)        # Android keeps its own copy

        def done(result, name=name):
            if getattr(result, "returncode", 1) == 0:
                shell.toast(tr("{name} installed. It is on the home screen.", name=name))
                shell.reload_apps()
            elif isinstance(result, Exception):
                shell.toast(tr(str(result)) or tr("{name} could not be downloaded", name=name))
            else:
                lines = (getattr(result, "stderr", "") or "").strip().splitlines()
                shell.toast(tr(lines[-1]) if lines else tr("{name} could not be installed", name=name))
            page.refresh()

        items.append(Item(tr("Install {name}", name=name), tr(about), "android",
                          action=lambda w=work, d=done, n=name: shell.busy(
                              tr("Installing {name}…", name=n), w, d, progress=True,
                              hint=tr("Connecting to f-droid.org…"))))
    return items


def store_page(shell):
    return ListPage(shell, tr("Store"), lambda p: store_items(shell, p), glyph="store",
                    subtitle=tr("Linux apps from Flathub. Only apps built for this "
                             "device are shown."))


def store_items(shell, page):
    from . import store
    from .widgets import run_async
    head = []
    if store.flatpak_available():
        head.append(Item(tr("Search Flathub"), tr("Find an app by name"), "search",
                         action=lambda: shell.push(PromptPage(
                             shell, tr("Search"), lambda q: shell.push(store_results(shell, q)),
                             subtitle=tr("Search Flathub for apps"), glyph="search"))))
    else:
        head.append(Item(tr("Flatpak is not installed"),
                         tr("Run Settings › System update to add app store support"), "close"))
    head += android_store_items(shell, page)
    if catalog.android_state() != "ready":
        head.append(Item(tr("Android app stores"), tr("Set up Android first to add F-Droid or "
                         "Aurora Store"), "android",
                         action=lambda: shell.push(android_page(shell))))
    if not store.flatpak_available():
        return head

    def show(result):
        if isinstance(result, Exception):
            return page.set_items(head + [Item(tr("Flathub could not be reached"),
                                               tr("Check the network connection"), "close")])
        apps, have = result
        page.set_items(head + [store_row(shell, a, have) for a in apps])

    page.set_items(head + [Item(tr("Loading popular apps…"))])
    run_async(lambda: (store.search("", 30), store.installed()), show)


def store_row(shell, app, have):
    return Item(app["name"], app["summary"], "store",
                tr("Installed") if app["id"] in have else "",
                action=lambda: shell.push(store_app_page(shell, app)))


def store_results(shell, query):
    from . import store
    from .widgets import run_async

    def build(page):
        def show(result):
            if isinstance(result, Exception):
                return page.set_items([Item(tr("Flathub could not be reached"),
                                            tr("Check the network connection"), "close")])
            apps, have = result
            page.set_items([store_row(shell, a, have) for a in apps]
                           or [Item(tr("No apps found"), tr("Try a different word"))])

        page.loading(tr("Searching…"))
        run_async(lambda: (store.search(query, 40), store.installed()), show)

    return ListPage(shell, f"“{query}”", build, subtitle=tr("Results from Flathub"),
                    glyph="search")


def store_app_page(shell, app):
    from . import store

    def build(page):
        installed = app["id"] in store.installed()

        def finish(result, text):
            ok, message = result if isinstance(result, tuple) else (
                False, tr("That did not work"))
            shell.toast(text if ok else tr(message))
            shell.reload_apps()
            page.refresh()

        def install():
            shell.busy(tr("Installing {name}…", name=app['name']),
                       lambda report: store.install(app["id"], report),
                       lambda r: finish(r, tr("{name} installed. It is on the home screen.",
                                           name=app["name"])),
                       hint=tr("Preparing…"), progress=True)

        def remove():
            shell.busy(tr("Removing {name}…", name=app['name']), lambda: store.uninstall(app["id"]),
                       lambda r: finish(r, tr("{name} removed", name=app["name"])))

        def open_it():
            found = next((a for a in shell.apps if a.id == f"flatpak:{app['id']}"), None)
            if found:
                shell.open_app(found)

        if installed:
            return [Item(tr("Open"), icon="check", action=open_it),
                    Item(tr("Remove"), tr("Uninstall this app"), "trash", action=remove)]
        return [Item(tr("Install"), app["id"], "plus", action=install)]

    return ListPage(shell, app["name"], build, subtitle=app["summary"], glyph="store")


# --- files --------------------------------------------------------------

def files_page(shell, folder=None):
    def open_file(path):
        if path.suffix.lower() == ".apk":
            return shell.push(android_page(shell))
        shell.report(shell.launcher.open_file(path))

    def build(_page):
        if folder is None:
            roots = storage_roots()
            return [Item(tr("Home") if r == Path.home() else r.name, str(r),
                         "folder" if r == Path.home() else "usb",
                         action=lambda r=r: shell.push(files_page(shell, r)))
                    for r in roots]
        try:
            entries = sorted((e for e in folder.iterdir() if not e.name.startswith(".")),
                             key=lambda e: (not e.is_dir(), e.name.lower()))
        except OSError:
            return [Item(tr("This folder cannot be opened"))]
        items = []
        for entry in entries:
            ext = entry.suffix.lower()
            if entry.is_dir():
                items.append(Item(entry.name, icon="folder",
                                  action=lambda e=entry: shell.push(files_page(shell, e))))
            elif ext in catalog.IMAGE_EXT:
                items.append(Item(entry.name, icon="image", action=lambda e=entry: open_file(e)))
            elif ext in catalog.MEDIA_EXT:
                items.append(Item(entry.name, icon="film", action=lambda e=entry: open_file(e)))
            elif ext == ".apk":
                items.append(Item(entry.name, tr("Android app package"), "android",
                                  action=lambda e=entry: open_file(e)))
        return items or [Item(tr("Nothing to play here"))]

    title = tr("Files") if folder is None else folder.name or str(folder)
    subtitle = (tr("Photos, videos and music. USB drives appear here when plugged in.")
                if folder is None else str(folder))
    return ListPage(shell, title, build, subtitle, "folder")


# --- per-app menu -------------------------------------------------------

def app_menu_items(shell, app):
    cfg = shell.cfg
    favorite = app.id in cfg["favorites"]

    def toggle_favorite():
        (cfg["favorites"].remove if favorite else cfg["favorites"].append)(app.id)
        shell.pop()
        shell.save()

    def close():
        shell.launcher.close(app)
        shell.pop()

    def hide():
        cfg["hidden"].append(app.id)
        if favorite:
            cfg["favorites"].remove(app.id)
        shell.pop()
        shell.save()

    def remove():
        catalog.remove_web_app(cfg, app.id)
        shell.pop()
        shell.save()

    def open_it():
        shell.pop()
        shell.open_app(app)

    items = [
        Item(tr("Open"), icon="check", action=open_it),
        Item(tr("Remove from favorites") if favorite else tr("Add to favorites"), icon="star",
             action=toggle_favorite),
    ]
    if shell.launcher.is_running(app) and app.kind != "android":
        items.append(Item(tr("Close app"), tr("It is still running in the background"), "close",
                          action=close))
    if app.kind == "web":
        items.append(Item(tr("Edit"), tr("Name, address, TV interface and zoom"), "settings",
                          action=lambda: shell.push(webapp_edit_page(shell, app.id))))
        items.append(Item(tr("Remove"), tr("Delete this web app from Lumen TV"), "trash",
                          action=remove))
    elif app.kind == "android":
        items.append(Item(tr("Hide"), tr("Restore hidden apps from Settings › Web apps"), "close",
                          action=hide))
    elif app.kind == "flatpak":
        def uninstall():
            from . import store

            def done(result):
                ok, message = result if isinstance(result, tuple) else (False, "")
                shell.toast(tr("{name} removed", name=app.name) if ok
                            else tr(message) if message else tr("Could not remove it"))
                shell.pop()
                shell.reload_apps()

            shell.busy(tr("Removing {name}…", name=app.name), lambda: store.uninstall(app.package), done)

        items.append(Item(tr("Uninstall"), tr("Remove this app from the device"), "trash",
                          action=uninstall))
    return items
