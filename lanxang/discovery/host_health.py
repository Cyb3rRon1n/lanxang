import json
import os
import time
import urllib.request
from datetime import timedelta

import psutil


FEEDS_FRESH = timedelta(hours=1)


def read_feeds(status_urls):
    """{name: its JSON, or {"error": why}} for each configured status feed."""

    feeds = {}

    for name, url in (status_urls or {}).items():

        try:
            with urllib.request.urlopen(url, timeout=3) as response:
                feeds[name] = json.load(response)

        except Exception as error:
            feeds[name] = {"error": str(error)}

    return feeds


def saved_feeds(host_status, status_urls, now):
    """What the last scan read from the feeds, so a page never waits for one that is down (3 s each). Read here only
    when there is no recent scan, or it didn't know a feed yet."""

    saved = ((host_status or {}).get("detail") or {}).get("feeds") or {}
    if set(status_urls) <= set(saved) and now - host_status["updated_at"] < FEEDS_FRESH:
        return {name: saved[name] for name in status_urls}

    return read_feeds(status_urls)


def get_host_health(status_urls=None):
    """
    The host's vital signs in one call: when it last booted (an
    unexplained restart is often the whole story), load, memory, the
    hottest reading per temperature sensor, root disk, plus any configured
    JSON status feeds (e.g. a RAID-card watchdog).
    """

    boot = psutil.boot_time()
    memory = psutil.virtual_memory()
    disk = psutil.disk_usage("/")

    temperatures, limits = {}, {}

    try:
        for sensor, readings in (psutil.sensors_temperatures() or {}).items():
            values = [reading for reading in readings if reading.current]
            if values:
                hottest = max(values, key=lambda reading: reading.current)
                temperatures[sensor] = hottest.current
                # the chip's own "high" limit; drivers report nonsense like 65261 for unset ones
                if hottest.high and 0 < hottest.high < 150:
                    limits[sensor] = hottest.high

    except (AttributeError, OSError):
        pass

    return {
        "booted_at": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(boot)),
        "uptime_hours": round((time.time() - boot) / 3600, 2),
        "load_average": [round(value, 2) for value in os.getloadavg()],
        "cpu_count": psutil.cpu_count(),
        "memory_percent": memory.percent,
        "swap_percent": psutil.swap_memory().percent,
        "root_disk_percent": disk.percent,
        "max_temperature_c_by_sensor": temperatures,
        "temperature_high_c_by_sensor": limits,
        "status_feeds": read_feeds(status_urls)
    }
