#!/usr/bin/env python3
"""The text on the right of sway's own bar (swaybar), for Settings > Appearance > Style: Classic sway.

Plain text in swaybar's own colours, the way sway's default bar shows it: Wi-Fi, volume, battery, CPU, memory and
the date (12- or 24-hour, as Settings > Appearance > Bar has it). A click on Wi-Fi opens Settings > Wi-Fi; on the
volume it mutes, scrolling changes it. The values come from Platform.sh.
Speaks swaybar's protocol (i3bar's) on standard output and reads the clicks from standard input. Usage: --classic"""
import json
import os
import re
import select
import subprocess
import sys
import time

CFG = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
SCRIPTS = os.path.join(CFG, "sway", "scripts")
SETTINGS = os.path.join(CFG, "sway", "settings.json")
ITEMS = ["network", "pulseaudio", "battery", "cpu", "memory", "date"]
LABEL = {"pulseaudio": "VOL", "battery": "BAT", "cpu": "CPU", "memory": "RAM"}
# what Platform.sh is asked each time: sound, CPU and memory every 2 seconds; Wi-Fi and battery every 10 seconds
MEASURE = r"""P=$1
printf 'volume\t%s %s\n' "$(sh "$P" volume get 2>/dev/null)" "$(sh "$P" volume muted 2>/dev/null)"
printf 'cpu\t%s\n' "$(sh "$P" cpu 2>/dev/null)"
printf 'memory\t%s\n' "$(sh "$P" memory 2>/dev/null)"
if [ "$2" = slow ]; then
  if sh "$P" has wifi 2>/dev/null; then printf 'wifi\t%s\n' "$(sh "$P" wifi 2>/dev/null | head -n 1)"; fi
  printf 'battery\t%s\n' "$(sh "$P" battery 2>/dev/null)"
fi"""
SLOW_EVERY = 10
# (item, mouse button) -> what to run: 1 left, 3 right, 4 scroll up, 5 scroll down
CLICKS = {("pulseaudio", 1): ["Volume.sh", "--toggle"], ("pulseaudio", 3): ["SettingsGUI.py", "--tab", "sound"],
          ("pulseaudio", 4): ["Volume.sh", "--inc"], ("pulseaudio", 5): ["Volume.sh", "--dec"],
          ("network", 1): ["SettingsGUI.py", "--tab", "wifi"]}
PERCENT = re.compile(r"^[0-9]{1,3}$")


def run(cmd, timeout=5):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              stdin=subprocess.DEVNULL).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def clock_format():
    """24-hour or 12-hour, as chosen in Settings > Appearance > Bar."""
    try:
        with open(SETTINGS, encoding="utf-8") as f:
            bar = json.load(f).get("bar")
        if isinstance(bar, dict) and bar.get("clock") == "12":
            return "%I:%M %p"
    except (OSError, ValueError, AttributeError):
        pass
    return "%H:%M"


_slow = {"at": None, "wifi": None, "battery": ""}


def measure():
    """{item: plain text} from Platform.sh (the same values as Waybar's)."""
    slow = _slow["at"] is None or time.monotonic() - _slow["at"] >= SLOW_EVERY
    got = {}
    for line in run(["sh", "-c", MEASURE, "sh", os.path.join(SCRIPTS, "Platform.sh")] + (["slow"] if slow else [])).splitlines():
        name, _tab, value = line.partition("\t")
        got[name] = value
    if slow:
        _slow.update(at=time.monotonic(), wifi=got.get("wifi"), battery=got.get("battery", "").strip())
    out = {}
    wifi = _slow["wifi"]
    if wifi is not None:                                # (a Wi-Fi card: its network and signal while connected)
        ssid, _tab, sig = wifi.partition("\t")
        out["network"] = (ssid.strip() + (" %s%%" % sig.strip() if PERCENT.match(sig.strip()) else "")).strip()
    vol, _sp, muted = got.get("volume", "").strip().partition(" ")
    if PERCENT.match(vol):
        out["pulseaudio"] = "muted" if muted.strip() == "yes" else vol + "%"
    bat = _slow["battery"].split()
    if bat and PERCENT.match(bat[0]):
        out["battery"] = bat[0] + "%" + (" CHR" if bat[1:] == ["charging"] else "")
    for m in ("cpu", "memory"):
        v = got.get(m, "").strip()
        if PERCENT.match(v):
            out[m] = v + "%"
    return out


def blocks():
    """Plain text, in swaybar's own colours, with its separators."""
    t = measure()
    out = []
    for m in ITEMS:
        if m == "date":
            text = time.strftime("%Y-%m-%d " + clock_format())
        else:
            text = t.get(m, "")
            if text and m in LABEL:
                text = "%s: %s" % (LABEL[m], text)
        if text:
            out.append({"name": m, "full_text": text, "markup": "none"})
    return out


def click(event):
    cmd = CLICKS.get((event.get("name"), event.get("button")))
    if not cmd:
        return
    try:
        subprocess.Popen([os.path.join(SCRIPTS, cmd[0])] + cmd[1:], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        pass


def main():
    out = sys.stdout
    first, buf = True, ""
    while True:
        line = json.dumps(blocks()) + "\n"
        # (the header goes out together with the first items: the bar's first frame already shows them)
        out.write(json.dumps({"version": 1, "click_events": True}) + "\n[\n" + line if first else "," + line)
        out.flush()
        first = False
        end = time.monotonic() + 2
        while True:
            left = end - time.monotonic()
            if left <= 0:
                break
            ready, _, _ = select.select([sys.stdin], [], [], left)
            if not ready:
                break
            chunk = os.read(sys.stdin.fileno(), 4096).decode("utf-8", "replace")
            if not chunk:                               # the bar is gone
                return 0
            buf += chunk
            clicked = False
            while "\n" in buf:
                line, buf = buf.split("\n", 1)
                line = line.strip().lstrip("[,").strip()
                if line.startswith("{"):
                    try:
                        click(json.loads(line))
                        clicked = True
                    except ValueError:
                        pass
            if clicked:
                time.sleep(0.3)                         # let the change happen, then show it
                break


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (BrokenPipeError, KeyboardInterrupt):
        try:                                            # (the bar is gone: nothing more to write at exit either)
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        except OSError:
            pass
        sys.exit(0)
