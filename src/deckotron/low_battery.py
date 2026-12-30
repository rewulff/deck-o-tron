"""When to speak up about the battery without being asked: off by default, once per discharge, never on the charger."""


class LowBattery:
    def __init__(self) -> None:
        self._told: int | None = None       # the limit it has spoken about since the Deck was last charged

    def due(self, battery: dict, limit: str) -> bool:
        """Whether the user should hear about it now. ``limit`` is the setting: "off" or percent."""
        if battery.get("state") != "Discharging":
            self._told = None
            return False
        return (limit.isdigit() and battery.get("percent") is not None and battery["percent"] <= int(limit)
                and (self._told is None or int(limit) < self._told))

    def told(self, limit: str) -> None:
        self._told = int(limit)


def texts(locale: dict, battery: dict, pick) -> tuple[str, str]:
    """What is said and what is shown. Our own words: no model is asked, so it works without a network and costs nothing."""
    shown = locale["ui"]["battery_shown"] if battery.get("remaining") else locale["ui"]["battery_shown_short"]
    return pick(locale["low_battery"]).format(**battery), shown.format(**battery)
